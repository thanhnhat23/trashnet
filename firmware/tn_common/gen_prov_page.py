import re,sys,pathlib
d=pathlib.Path(__file__).parent
h=re.sub(r"\n\s*","\n",(d/"prov_page.html").read_text("utf-8").strip())
o="/* Generated from prov_page.html by gen_prov_page.py; do not edit. */\n#pragma once\nstatic const char PROV_PAGE[] =\n"
for l in h.split("\n"): o+="    \""+l.replace("\\","\\\\").replace("\"","\\\"")+"\\n\"\n"
(d/"prov_page.h").write_text(o+";\n","utf-8")
