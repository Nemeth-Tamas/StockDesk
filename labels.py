"""Code 128 subset B for internal StockDesk SKUs, with checksum and quiet zones."""
from html import escape
import re
PATTERNS = (
'212222','222122','222221','121223','121322','131222','122213','122312','132212','221213','221312','231212',
'112232','122132','122231','113222','123122','123221','223211','221132','221231','213212','223112','312131',
'311222','321122','321221','312212','322112','322211','212123','212321','232121','111323','131123','131321',
'112313','132113','132311','211313','231113','231311','112133','112331','132131','113123','113321','133121',
'313121','211331','231131','213113','213311','213131','311123','311321','331121','312113','312311','332111',
'314111','221411','431111','111224','111422','121124','121421','141122','141221','112214','112412','122114',
'122411','142112','142211','241211','221114','413111','241112','134111','111242','121142','121241','114212',
'124112','124211','411212','421112','421211','212141','214121','412121','111143','111341','131141','114113',
'114311','411113','411311','113141','114131','311141','411131','211412','211214','211232','2331112')
def code128_values(sku):
    if not re.fullmatch(r'SD-[0-9]{6,12}',sku): raise ValueError('Invalid SKU')
    values=[104]+[ord(c)-32 for c in sku]
    return values+[(values[0]+sum(i*v for i,v in enumerate(values[1:],1)))%103,106]

def barcode_svg(sku):
    x=10; bars=[]
    for value in code128_values(sku):
        for i,width in enumerate(PATTERNS[value]):
            n=int(width)
            if i%2==0: bars.append(f'<rect x="{x}" y="0" width="{n}" height="60"/>')
            x+=n
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {x+10} 60" preserveAspectRatio="none" shape-rendering="crispEdges" aria-label="{escape(sku)}">{"".join(bars)}</svg>'

def label_html(sku,name,width=50,height=30):
    # Browser print dialog only: confirmation of physical output is a separate action.
    return f'''<!doctype html><html lang="hu"><meta charset="utf-8"><title>{escape(sku)} címke</title>
<style>@page{{size:{width}mm {height}mm;margin:0}}*{{box-sizing:border-box}}body{{margin:0;font:12px Arial,sans-serif}}.label{{width:{width}mm;height:{height}mm;padding:1.5mm;display:flex;flex-direction:column;justify-content:space-between;overflow:hidden;color:black;background:white}}.name{{font-size:9pt;line-height:1.1;max-height:2.2em;overflow:hidden;overflow-wrap:anywhere;font-weight:bold}}.barcode{{flex:1;min-height:0;margin:1mm 0}}svg{{width:100%;height:100%;display:block}}.sku{{text-align:center;font:9pt monospace}}@media print{{button,p{{display:none}}}}</style>
<body><div class="label"><div class="name">{escape(name)}</div><div class="barcode">{barcode_svg(sku)}</div><div class="sku">{escape(sku)}</div></div><button onclick="window.print()">Nyomtatás</button><p>Nyomtatás után az eredeti ablakban jelöld nyomtatottnak. 100% méret, margó nélkül.</p></body></html>'''
