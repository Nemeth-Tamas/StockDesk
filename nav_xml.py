"""Conservative preview of NAV Online Számla 3.0 InvoiceData XML.
No network, no database writes. Unsupported documents fail closed.
"""
import csv,io,re
from decimal import Decimal
from datetime import date
from xml.etree import ElementTree as ET
from invoices import decimal_value,canonical,parse_csv
NS={'n':'http://schemas.nav.gov.hu/OSA/3.0/data','b':'http://schemas.nav.gov.hu/OSA/3.0/base'}
MAX_XML=500000

def field(node,path,required=True):
    value=node.findtext(path,namespaces=NS)
    value=value.strip() if value is not None else ''
    if required and not value: raise ValueError('Hiányzó XML mező: '+path)
    return value

def node_at(node,path):
    result=node.find(path,NS)
    if result is None: raise ValueError('Hiányzó XML elem: '+path)
    return result

def preview(raw):
    if not isinstance(raw,str) or not 1<=len(raw)<=MAX_XML: raise ValueError('Üres vagy túl nagy XML.')
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)',raw,re.I): raise ValueError('DTD és entitásdeklaráció nem engedélyezett.')
    try: root=ET.fromstring(raw)
    except ET.ParseError: raise ValueError('Érvénytelen XML.') from None
    if root.tag!='{'+NS['n']+'}InvoiceData': raise ValueError('NAV 3.0 InvoiceData XML szükséges (nem API válasz vagy PDF).')
    number=field(root,'n:invoiceNumber')
    issued=date.fromisoformat(field(root,'n:invoiceIssueDate')).isoformat()
    main=node_at(root,'n:invoiceMain')
    if len(main)!=1: raise ValueError('Kötegelt számla nem támogatott.')
    invoice=node_at(main,'n:invoice')
    if invoice.find('n:invoiceReference',NS) is not None: raise ValueError('Módosító vagy sztornó számla nem támogatott.')
    head=node_at(invoice,'n:invoiceHead')
    supplier=field(head,'n:supplierInfo/n:supplierName')
    if len(supplier)>150 or len(number)>150: raise ValueError('Túl hosszú szállítónév vagy számlaszám.')
    if field(head,'n:invoiceDetail/n:currencyCode')!='HUF' or field(head,'n:invoiceDetail/n:invoiceCategory')!='NORMAL':
        raise ValueError('Csak normál HUF számla támogatott.')
    customer=field(head,'n:customerInfo/n:customerVatData/n:customerTaxNumber/b:taxpayerId',False)
    supplier_tax=field(head,'n:supplierInfo/n:supplierTaxNumber/b:taxpayerId',False)
    lines_node=node_at(invoice,'n:invoiceLines')
    if field(lines_node,'n:mergedItemIndicator') not in ('false','0'):
        raise ValueError('Összevont számlasor nem támogatott.')
    xml_lines=lines_node.findall('n:line',NS)
    if not 1<=len(xml_lines)<=1000: raise ValueError('Nincs számlasor vagy túl sok számlasor.')
    out=io.StringIO(newline='');writer=csv.writer(out,delimiter=';',lineterminator='\n')
    writer.writerow(['code','name','quantity','net_unit_huf','vat_percent'])
    rows=[];skipped=[];warnings=[];seen=set()
    if field(root,'n:completenessIndicator',False) not in ('true','1'):
        warnings.append('Az adatszolgáltatás nem igazoltan teljes számlakép; hasonlítsd össze az eredeti számlával.')
    for line in xml_lines:
        pos=field(line,'n:lineNumber')
        if not re.fullmatch(r'[1-9][0-9]{0,8}',pos) or pos in seen: raise ValueError('Érvénytelen vagy ismételt számlasorszám.')
        seen.add(pos)
        if any(line.find('n:'+tag,NS) is not None for tag in ('lineModificationReference','advanceData','aggregateInvoiceLineData','referencesToOtherLines')) or field(line,'n:depositIndicator',False) in ('true','1'):
            raise ValueError('Nem támogatott előleg, betét, módosítás vagy kapcsolt tétel: '+pos)
        name=field(line,'n:lineDescription')
        nature=field(line,'n:lineNatureIndicator',False)
        if nature in ('SERVICE','OTHER'):
            skipped.append({'position':int(pos),'name':name,'reason':nature})
            continue
        if nature not in ('','PRODUCT'): raise ValueError('Ismeretlen tételjelleg: '+pos)
        if nature=='': warnings.append('A(z) '+pos+'. sor tételjellege hiányzik; ellenőrizd, hogy valóban készletáru.')
        if field(line,'n:unitOfMeasure')!='PIECE': raise ValueError('Csak darab alapú készlettétel támogatott: '+pos)
        qty=decimal_value(field(line,'n:quantity'),1000000,6)
        if qty<=0 or qty!=qty.to_integral_value(): raise ValueError('Nem pozitív egész darabszám: '+pos)
        amount=node_at(line,'n:lineAmountsNormal')
        net=decimal_value(field(amount,'n:lineNetAmountData/n:lineNetAmount'),1000000000,4)
        rate_node=node_at(amount,'n:lineVatRate')
        if len(rate_node)!=1 or rate_node.find('n:vatPercentage',NS) is None:
            raise ValueError('Különleges ÁFA kezelés nem támogatott: '+pos)
        rate=decimal_value(field(rate_node,'n:vatPercentage'),1,4)*100
        unit=net/qty
        if unit!=unit.quantize(Decimal('0.0001')): raise ValueError('A nettó egységár nem adható meg pontosan négy tizedessel: '+pos)
        candidates=[]
        for code in line.findall('n:productCodes/n:productCode',NS):
            category=field(code,'n:productCodeCategory')
            if category in ('OWN','OTHER'):
                value=field(code,'n:productCodeOwnValue',False) or field(code,'n:productCodeValue',False)
                if value and value not in candidates: candidates.append(value)
        # Supplier-specific codes must NOT be assumed globally unique. Expose
        # them in preview, leave the matching code blank until user confirms.
        rows.append({'position':int(pos),'name':name,'quantity':int(qty),'net_unit_huf':canonical(unit),'vat_percent':canonical(rate),'candidate_codes':candidates})
        writer.writerow(['',name,int(qty),canonical(unit),canonical(rate)])
    if not rows: raise ValueError('Nincs importálható készlettétel.')
    if skipped: warnings.append('A nem termék jellegű sorok kimaradnak; ezek költségét nem osztjuk szét.')
    warnings.append('A szállítói cikkszámok csak jelöltek. Párosítás előtt ellenőrizd őket; nem automatikusan globális EAN-ok.')
    raw_csv=out.getvalue();parse_csv(raw_csv)
    return {'supplier':supplier,'number':number,'issued':issued,'supplier_taxpayer_id':supplier_tax,'customer_taxpayer_id':customer,'csv':raw_csv,'rows':rows,'skipped':skipped,'warnings':warnings,'net_product_total_huf':canonical(sum(Decimal(r['net_unit_huf'])*r['quantity'] for r in rows))}
