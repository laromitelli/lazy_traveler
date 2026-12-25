"""Read the ISTAT 'Elenco comuni italiani' xlsx with the standard library."""

import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
M = "{" + NS["m"] + "}"


def _rows(path: Path) -> Iterator[dict[str, str]]:
    z = zipfile.ZipFile(path)
    shared = ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)
    strings = ["".join(t.text or "" for t in si.iter(f"{M}t")) for si in shared]
    sheet = ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml"))
    for r in sheet.iter(f"{M}row"):
        row: dict[str, str] = {}
        for c in r.findall("m:c", NS):
            v = c.find("m:v", NS)
            ref = re.match(r"[A-Z]+", c.get("r") or "")
            if v is not None and v.text is not None and ref:
                row[ref.group(0)] = strings[int(v.text)] if c.get("t") == "s" else v.text
        yield row


def capoluoghi(path: Path) -> list[dict[str, str]]:
    """Every comune capoluogo: {istat, name, name_other, region, unit, sigla}."""
    rows = _rows(path)
    head = {v.replace("\n", " ").strip(): k for k, v in next(rows).items()}

    def col(prefix: str) -> str:
        return next(k for n, k in head.items() if n.startswith(prefix))

    flag, name = col("Flag Comune capoluogo"), col("Denominazione in italiano")
    other, region = col("Denominazione altra lingua"), col("Denominazione Regione")
    unit, sigla = col("Denominazione dell'Unità territoriale"), col("Sigla automobilistica")
    code = col("Codice Comune formato alfanumerico")
    return [
        {
            "istat": r[code],
            "name": r[name],
            "name_other": r.get(other, ""),
            "region": r[region],
            "unit": r[unit],
            "sigla": r.get(sigla, ""),
        }
        for r in rows
        if r.get(flag) == "1"
    ]
