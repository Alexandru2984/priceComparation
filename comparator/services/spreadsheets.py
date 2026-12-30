"""Bound the resources used by administrative spreadsheet imports."""

import io
import zipfile
from xml.etree.ElementTree import ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import iterparse
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

MAX_ROWS = 5000
MAX_COLUMNS = 128
MAX_XLSX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 512
SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _check_sheet(stream):
    # Check sparse coordinates as well as advertised dimensions before handing
    # the file to pandas/openpyxl, which may materialize missing cells.
    for _, element in iterparse(stream, events=("end",)):
        if element.tag == f"{SHEET_NS}dimension":
            _, _, column, row = range_boundaries(element.attrib["ref"])
        elif element.tag == f"{SHEET_NS}row":
            row, column = int(element.get("r", "1")), 1
        elif element.tag == f"{SHEET_NS}c" and element.get("r"):
            row, column = coordinate_to_tuple(element.attrib["r"])
        else:
            element.clear()
            continue
        if row > MAX_ROWS + 1 or column > MAX_COLUMNS:
            raise ValueError(f"O foaie poate avea maximum {MAX_ROWS} rânduri de date și {MAX_COLUMNS} coloane.")
        element.clear()


def validate_xlsx_archive(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS or sum(item.file_size for item in members) > MAX_XLSX_UNCOMPRESSED:
                raise ValueError("Fișierul XLSX depășește limitele de decomprimare.")
            if len({item.filename for item in members}) != len(members):
                raise ValueError("Fișierul XLSX conține componente duplicate.")
            for member in members:
                name = member.filename.lower()
                if "vbaproject" in name or name.startswith("xl/macrosheets/"):
                    raise ValueError("Fișierul XLSX conține macrocomenzi.")
                if name.startswith("xl/worksheets/") and name.endswith(".xml") and "/_rels/" not in name:
                    with archive.open(member) as stream:
                        _check_sheet(stream)
    except (zipfile.BadZipFile, ParseError, DefusedXmlException, KeyError, RuntimeError, TypeError) as exc:
        raise ValueError("Fișierul XLSX nu este valid.") from exc
