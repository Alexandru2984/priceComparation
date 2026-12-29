from django.urls import path

from . import (
    views,
    views_admin,
    views_catalog,
    views_documents,
    views_inventory,
    views_metro,
    views_notifications,
    views_reports,
    views_suppliers,
)
from .auth import app_admin_required, staff_member_required

app_name = "comparator"

urlpatterns = [
    path("", staff_member_required(views.dashboard), name="dashboard"),
    path("jurnal/", app_admin_required(views_admin.activity_log), name="activity_log"),
    path("exporturi/", app_admin_required(views_admin.data_export_index), name="data_export_index"),
    path(
        "exporturi/descarca/",
        app_admin_required(views_admin.data_export_download),
        name="data_export_download",
    ),
    path("operare/", app_admin_required(views_admin.operations), name="operations"),
    path("stare/", staff_member_required(views_admin.readiness), name="readiness"),
    path(
        "rapoarte/saptamanal/",
        staff_member_required(views_reports.weekly_report),
        name="weekly_report",
    ),
    path(
        "rapoarte/saptamanal/export/",
        staff_member_required(views_reports.weekly_report_export),
        name="weekly_report_export",
    ),
    path(
        "calitate-potriviri/",
        staff_member_required(views_reports.matching_quality),
        name="matching_quality",
    ),
    path(
        "calibrare-ocr/",
        staff_member_required(views_reports.ocr_evaluation),
        name="ocr_evaluation",
    ),
    path("furnizori/", staff_member_required(views_suppliers.supplier_list), name="supplier_list"),
    path("furnizori/analiza/", staff_member_required(views_reports.supplier_report), name="supplier_report"),
    path(
        "furnizori/analiza/export/",
        staff_member_required(views_reports.supplier_report),
        {"export": True},
        name="supplier_report_export",
    ),
    path(
        "configurare/import-initial/",
        app_admin_required(views_suppliers.initial_import_create),
        name="initial_import_create",
    ),
    path(
        "configurare/import-initial/sablon/",
        app_admin_required(views_suppliers.initial_import_template),
        name="initial_import_template",
    ),
    path(
        "configurare/import-initial/<int:pk>/",
        app_admin_required(views_suppliers.initial_import_detail),
        name="initial_import_detail",
    ),
    path(
        "configurare/import-initial/<int:pk>/aplica/",
        app_admin_required(views_suppliers.initial_import_confirm),
        name="initial_import_confirm",
    ),
    path("furnizori/adauga/", app_admin_required(views_suppliers.supplier_create), name="supplier_create"),
    path(
        "furnizori/<int:pk>/parsare/",
        app_admin_required(views_suppliers.supplier_parsing_profile),
        name="supplier_parsing_profile",
    ),
    path(
        "furnizori/liste-pret/importa/",
        app_admin_required(views_suppliers.supplier_price_import_create),
        name="supplier_price_import_create",
    ),
    path(
        "furnizori/liste-pret/<int:pk>/",
        app_admin_required(views_suppliers.supplier_price_import_detail),
        name="supplier_price_import_detail",
    ),
    path(
        "furnizori/liste-pret/<int:pk>/confirma/",
        app_admin_required(views_suppliers.supplier_price_import_confirm),
        name="supplier_price_import_confirm",
    ),
    path("catalog/", staff_member_required(views_catalog.product_list), name="product_list"),
    path("catalog/cauta/", staff_member_required(views_catalog.product_search), name="product_search"),
    path("catalog/<int:pk>/", staff_member_required(views_catalog.product_detail), name="product_detail"),
    path(
        "catalog/export/<str:file_format>/",
        staff_member_required(views_catalog.catalog_export),
        name="catalog_export",
    ),
    path("catalog/adauga/", app_admin_required(views_catalog.product_create), name="product_create"),
    path(
        "catalog/scaneaza-ean/",
        staff_member_required(views_catalog.barcode_scanner),
        name="barcode_scanner",
    ),
    path("catalog/ean/cauta/", staff_member_required(views_catalog.barcode_lookup), name="barcode_lookup"),
    path("catalog/ean/asociaza/", staff_member_required(views_catalog.barcode_assign), name="barcode_assign"),
    path("alerte/", staff_member_required(views_catalog.price_alert_list), name="price_alert_list"),
    path(
        "alerte/<int:pk>/sterge/",
        app_admin_required(views_catalog.price_alert_delete),
        name="price_alert_delete",
    ),
    path(
        "notificari/",
        staff_member_required(views_notifications.notification_settings),
        name="notification_settings",
    ),
    path(
        "notificari/aboneaza/",
        staff_member_required(views_notifications.push_subscribe),
        name="push_subscribe",
    ),
    path(
        "notificari/dezaboneaza/",
        staff_member_required(views_notifications.push_unsubscribe),
        name="push_unsubscribe",
    ),
    path(
        "notificari/test/",
        staff_member_required(views_notifications.push_test),
        name="push_test",
    ),
    path(
        "cumparaturi/",
        staff_member_required(views_inventory.shopping_list_index),
        name="shopping_list_index",
    ),
    path(
        "cumparaturi/<int:pk>/",
        staff_member_required(views_inventory.shopping_list_detail),
        name="shopping_list_detail",
    ),
    path(
        "cumparaturi/<int:pk>/editeaza/",
        staff_member_required(views_inventory.shopping_list_edit),
        name="shopping_list_edit",
    ),
    path("cumparaturi/<int:pk>/arhiva/", staff_member_required(views_inventory.shopping_list_archive), name="shopping_list_archive"),
    path("cumparaturi/<int:pk>/copiaza/", staff_member_required(views_inventory.shopping_list_duplicate), name="shopping_list_duplicate"),
    path(
        "cumparaturi/articol/<int:pk>/bifeaza/",
        staff_member_required(views_inventory.shopping_list_item_toggle),
        name="shopping_list_item_toggle",
    ),
    path(
        "cumparaturi/articol/<int:pk>/sterge/",
        staff_member_required(views_inventory.shopping_list_item_delete),
        name="shopping_list_item_delete",
    ),
    path("stoc/", staff_member_required(views_inventory.inventory_index), name="inventory_index"),
    path(
        "stoc/vanzari/importa/",
        app_admin_required(views_inventory.sales_import_create),
        name="sales_import_create",
    ),
    path(
        "stoc/vanzari/<int:pk>/",
        app_admin_required(views_inventory.sales_import_detail),
        name="sales_import_detail",
    ),
    path(
        "stoc/vanzari/<int:pk>/aplica/",
        app_admin_required(views_inventory.sales_import_apply),
        name="sales_import_apply",
    ),
    path(
        "stoc/vanzari/linii/<int:pk>/editeaza/",
        app_admin_required(views_inventory.sales_import_line_edit),
        name="sales_import_line_edit",
    ),
    path("marje/", staff_member_required(views_inventory.margin_analysis), name="margin_analysis"),
    path(
        "stoc/reaprovizionare/",
        app_admin_required(views_inventory.inventory_replenishment_create),
        name="inventory_replenishment_create",
    ),
    path(
        "stoc/<int:pk>/editeaza/",
        app_admin_required(views_inventory.inventory_item_edit),
        name="inventory_item_edit",
    ),
    path(
        "stoc/<int:pk>/miscare/",
        app_admin_required(views_inventory.stock_movement_create),
        name="stock_movement_create",
    ),
    path("metro/", staff_member_required(views_metro.metro_list), name="metro_list"),
    path(
        "metro/abateri/",
        staff_member_required(views_metro.metro_price_anomalies),
        name="metro_price_anomalies",
    ),
    path(
        "metro/abateri/<int:pk>/revizuieste/",
        app_admin_required(views_metro.metro_price_anomaly_review),
        name="metro_price_anomaly_review",
    ),
    path("metro/adauga/", app_admin_required(views_metro.metro_offer_create), name="metro_offer_create"),
    path("metro/importa/", app_admin_required(views_metro.metro_import), name="metro_import"),
    path(
        "metro/sincronizeaza-documente/",
        app_admin_required(views_metro.metro_sync_documents),
        name="metro_sync_documents",
    ),
    path("metro/scanari/", app_admin_required(views_metro.metro_scrape_list), name="metro_scrape_list"),
    path(
        "metro/scanari/porneste/",
        app_admin_required(views_metro.metro_scrape_start),
        name="metro_scrape_start",
    ),
    path(
        "metro/scanari/catalog-complet/",
        app_admin_required(views_metro.metro_scrape_mass_start),
        name="metro_scrape_mass_start",
    ),
    path(
        "metro/scanari/catalog-api/",
        app_admin_required(views_metro.metro_scrape_api_start),
        name="metro_scrape_api_start",
    ),
    path(
        "metro/scanari/extindere-rapida/",
        app_admin_required(views_metro.metro_scrape_breadth_start),
        name="metro_scrape_breadth_start",
    ),
    path(
        "metro/scanari/acoperire-alfabetica/",
        app_admin_required(views_metro.metro_scrape_alphabet_start),
        name="metro_scrape_alphabet_start",
    ),
    path(
        "metro/scanari/sitemap/",
        app_admin_required(views_metro.metro_sitemap_import),
        name="metro_sitemap_import",
    ),
    path(
        "metro/scanari/<int:pk>/",
        app_admin_required(views_metro.metro_scrape_detail),
        name="metro_scrape_detail",
    ),
    path(
        "metro/scanari/<int:pk>/importa/",
        app_admin_required(views_metro.metro_scrape_import),
        name="metro_scrape_import",
    ),
    path("facturi/", staff_member_required(views_documents.invoice_list), name="invoice_list"),
    path("facturi/inbox/", staff_member_required(views_documents.document_inbox), name="document_inbox"),
    path("facturi/adauga/", staff_member_required(views_documents.invoice_create), name="invoice_create"),
    path("facturi/<int:pk>/", staff_member_required(views_documents.invoice_detail), name="invoice_detail"),
    path("facturi/<int:pk>/editeaza/", staff_member_required(views_documents.invoice_edit), name="invoice_edit"),
    path("facturi/<int:pk>/sterge/", app_admin_required(views_documents.invoice_delete), name="invoice_delete"),
    path(
        "facturi/<int:pk>/fisier/",
        staff_member_required(views_documents.invoice_file_download),
        name="invoice_file_download",
    ),
    path(
        "facturi/<int:pk>/pagini/adauga/",
        staff_member_required(views_documents.invoice_pages_add),
        name="invoice_pages_add",
    ),
    path(
        "documente/pagini/<int:pk>/fisier/",
        staff_member_required(views_documents.document_page_download),
        name="document_page_download",
    ),
    path(
        "documente/pagini/<int:pk>/muta/",
        staff_member_required(views_documents.document_page_move),
        name="document_page_move",
    ),
    path(
        "documente/pagini/<int:pk>/sterge/",
        staff_member_required(views_documents.document_page_delete),
        name="document_page_delete",
    ),
    path(
        "facturi/<int:pk>/proceseaza/",
        staff_member_required(views_documents.invoice_process),
        name="invoice_process",
    ),
    path(
        "facturi/<int:pk>/calibrare-ocr/",
        staff_member_required(views_documents.invoice_evaluation_toggle),
        name="invoice_evaluation_toggle",
    ),
    path(
        "facturi/<int:pk>/versiuni/<int:revision_pk>/restaureaza/",
        staff_member_required(views_documents.invoice_revision_restore),
        name="invoice_revision_restore",
    ),
    path(
        "facturi/<int:pk>/revizuieste/",
        staff_member_required(views_documents.invoice_lines_review),
        name="invoice_lines_review",
    ),
    path(
        "facturi/<int:pk>/linie/adauga/",
        staff_member_required(views_documents.line_create),
        name="line_create",
    ),
    path("linii/<int:pk>/editeaza/", staff_member_required(views_documents.line_edit), name="line_edit"),
    path("linii/<int:pk>/sterge/", staff_member_required(views_documents.line_delete), name="line_delete"),
]
