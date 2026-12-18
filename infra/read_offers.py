"""Offline extraction of supplementary offers. Never overwrite a regular price."""
import datetime
import json
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path


def run(*args):
    return subprocess.run(args,timeout=50,capture_output=True,check=True).stdout.decode("utf-8","replace")


def extract(path):
    ext=path.suffix.lower()
    if ext==".xml":
        raw=path.read_bytes()
        if b"<!DOCTYPE" in raw.upper() or b"\x00" in raw:
            raise ValueError("XML inválido")
        doc=ET.fromstring(raw)
        for product in doc.findall(".//{*}det/{*}prod"):
            yield product.findtext("{*}xProd",""), product.findtext("{*}vUnCom",""),"Documento fiscal"
        return
    def ocr(file):
        return run("tesseract",str(file),"stdout","-l","por","--psm","6")
    if ext==".pdf":
        text=run("pdftotext","-l","12","-layout",str(path),"-")
        if not re.search(r"\d+[,.]\d\d",text):
            with tempfile.TemporaryDirectory() as tmp:
                run("pdftoppm","-scale-to","1800","-l","12","-png",str(path),tmp+"/page")
                text="\n".join(ocr(f) for f in sorted(Path(tmp).glob("*.png")))
    elif ext==".txt":
        text=path.read_text(encoding="utf-8")
    else:
        text=ocr(path)
    for line in text.splitlines():
        match=re.fullmatch(r"\s*(.{4,120}?)\s+(?:R\$\s*)?(\d{1,5}[,.]\d{2})\s*",line)
        if match and not re.search(r"\d+[,.]\d{2}\b|clube|cart[aã]o|a partir|leve \d|app\b",match[1],re.I):
            yield match[1],match[2].replace(",","."),"Encarte"


def refresh():
    rows=[]
    today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).date()
    for file in Path("/input").iterdir():
        if file.suffix.lower() not in {".jpg",".jpeg",".png",".pdf",".xml",".txt"} or file.is_symlink():
            continue
        try:
            shop,start,end,label=file.stem.split("__",3)
            if not datetime.date.fromisoformat(start)<=today<=datetime.date.fromisoformat(end) or file.stat().st_size>16000000:
                continue
            for name,price,kind in extract(file):
                if name and 0<float(price)<100000:
                    rows.append(dict(shop=shop,start=start,end=end,source=label[:80],name=name.strip()[:150],price=round(float(price),2),kind=kind))
                if len(rows)>=5000:
                    break
        except Exception as error:
            print("Falha de leitura",type(error).__name__)
        if len(rows)>=5000:
            break
    target=Path("/result/offers.tmp")
    target.write_text(json.dumps(rows))
    target.replace("/result/offers.json")
    print("Leituras disponíveis",len(rows))

if __name__=="__main__":
    while True:
        refresh()
        time.sleep(300)
