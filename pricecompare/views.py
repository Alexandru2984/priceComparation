from decimal import Decimal

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_safe
from two_factor.views import LoginView as TwoFactorLoginView

from .forms import PublicComparisonForm


class PriceMatchLoginView(TwoFactorLoginView):
    """Use password-only login when MFA is explicitly disabled."""

    def get_prefix(self, request, *args, **kwargs):
        return "login_view"

    def has_token_step(self):
        return settings.MFA_REQUIRED and super().has_token_step()

    def has_backup_step(self):
        return settings.MFA_REQUIRED and super().has_backup_step()

    condition_dict = {
        TwoFactorLoginView.TOKEN_STEP: has_token_step,
        TwoFactorLoginView.BACKUP_STEP: has_backup_step,
    }


@require_safe
def public_demo(request):
    if request.user.is_staff:
        return redirect("comparator:dashboard")
    form = PublicComparisonForm(request.GET or {
        "unit": "L", "quantity": "10", "size_a": "6", "price_a": "32.40", "size_b": "2", "price_b": "11.40",
    })
    comparison = form.comparison() if form.is_valid() else None
    return render(
        request,
        "public_demo.html",
        {
            "public_mode": True,
            "canonical_url": request.build_absolute_uri(reverse("public_demo")),
            "social_image_url": request.build_absolute_uri(static("social-preview.png")),
            "comparison_form": form,
            "public_comparison": comparison,
            "mock_comparisons": [
                {
                    "product": "Iaurt natur 400 g",
                    "supplier": "Furnizor demonstrativ",
                    "invoice_price": Decimal("9.48"),
                    "metro_price": Decimal("8.75"),
                    "difference": Decimal("8.3"),
                    "status": "MAI_SCUMP",
                },
                {
                    "product": "Apă plată 2 L",
                    "supplier": "Distribuitor demonstrativ",
                    "invoice_price": Decimal("2.10"),
                    "metro_price": Decimal("2.32"),
                    "difference": Decimal("-9.5"),
                    "status": "MAI_IEFTIN",
                },
                {
                    "product": "Ulei floarea-soarelui 1 L",
                    "supplier": "Furnizor demonstrativ",
                    "invoice_price": Decimal("7.90"),
                    "metro_price": Decimal("7.90"),
                    "difference": Decimal("0"),
                    "status": "EGAL",
                },
            ],
        },
    )



@require_safe
def robots_txt(request):
    if settings.DEPLOYMENT_ENVIRONMENT == "staging":
        return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
    sitemap = request.build_absolute_uri(reverse("sitemap"))
    return HttpResponse(
        f"User-agent: *\nDisallow: /app/\nDisallow: /admin/\nDisallow: /account/\nSitemap: {sitemap}\n",
        content_type="text/plain",
    )


@require_safe
def sitemap(request):
    if settings.DEPLOYMENT_ENVIRONMENT == "staging":
        return HttpResponse(status=404)
    return render(
        request, "sitemap.xml",
        {"canonical_url": request.build_absolute_uri(reverse("public_demo"))},
        content_type="application/xml",
    )


def service_worker(request):
    response = render(request, "service_worker.js", content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


def _error_response(request, status, title, message):
    return render(
        request,
        "errors/error.html",
        {"status": status, "error_title": title, "error_message": message},
        status=status,
    )


def bad_request(request, exception=None):
    return _error_response(
        request,
        400,
        "Cerere invalidă",
        "Datele trimise nu au putut fi procesate. Verifică formularul și încearcă din nou.",
    )


def permission_denied(request, exception=None):
    return _error_response(
        request,
        403,
        "Acces restricționat",
        "Contul autentificat nu are permisiunea necesară pentru această operație.",
    )


def page_not_found(request, exception=None):
    return _error_response(
        request,
        404,
        "Pagina nu există",
        "Adresa cerută nu corespunde niciunei pagini disponibile.",
    )


def server_error(request):
    return _error_response(
        request,
        500,
        "Eroare temporară",
        "Operația nu a putut fi finalizată. Încearcă din nou și verifică jurnalul dacă problema persistă.",
    )
