"""Read the ISTAT 'Elenco comuni italiani' xlsx with the standard library."""
import re
import xml.etree.ElementTree as ET
import zipfile

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _rows(path):
    z = zipfile.ZipFile(path)
    strings = ["".join(t.text or "" for t in si.iter("{%s}t" % NS["m"]))
               for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
    sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    for r in sheet.iter("{%s}row" % NS["m"]):
        row = {}
        for c in r.findall("m:c", NS):
            v = c.find("m:v", NS)
            if v is not None:
                col = re.match(r"[A-Z]+", c.get("r")).group(0)
                row[col] = strings[int(v.text)] if c.get("t") == "s" else v.text
        yield row


def capoluoghi(path):
    """[{istat, name, name_other, region, unit, sigla}] for every comune capoluogo."""
    rows = _rows(path)
    head = {v.replace("\n", " ").strip(): k for k, v in next(rows).items()}
    find = lambda prefix: next(k for n, k in head.items() if n.startswith(prefix))
    flag, name, other = find("Flag Comune capoluogo"), find("Denominazione in italiano"), find("Denominazione altra lingua")
    region, unit, sigla = find("Denominazione Regione"), find("Denominazione dell'Unità territoriale"), find("Sigla automobilistica")
    code = find("Codice Comune formato alfanumerico")
    return [{"istat": r[code], "name": r[name], "name_other": r.get(other, ""), "region": r[region],
             "unit": r[unit], "sigla": r.get(sigla, "")}
            for r in rows if r.get(flag) == "1"]
