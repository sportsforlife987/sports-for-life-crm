"""Portable Sports Flow downloads, using only Python's standard library."""
import csv
import io
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape


def rows(data):
    monthly = data.get('monthly_phone_outcomes')
    if monthly is not None:
        headings = ['Sports']
        for month in monthly['months']:
            headings.extend(f'{month} {outcome}' for outcome in monthly['outcomes'])
            headings.append(f'{month} total')
        yield [*headings, 'Grand total']
        for row in [*monthly['rows'], monthly['totals']]:
            values = [row['name']]
            for counts in row['values']:
                values.extend([*counts, sum(counts)])
            yield [*values, row['total']]
        return
    total = not (data['filters']['report'] in ('overview', 'leads') and data['filters']['layout'] == 'status')
    yield ['Sport', 'Centre', 'Row type'] + [f"{c['group']} {c['label']}".strip() for c in data['columns']] + (['Grand total'] if total else [])
    for sport in data['rows']:
        yield [sport['name'], '', 'Sport subtotal'] + sport['values'] + ([sport['total']] if total else [])
        for centre in sport['centres']:
            yield [sport['name'], centre['name'], 'Centre'] + centre['values'] + ([centre['total']] if total else [])
    yield ['Grand total', '', 'Grand total'] + data['totals']['values'] + ([data['totals']['total']] if total else [])


def csv_bytes(data, values=None):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    for row in (rows(data) if values is None else values):
        # Spreadsheet applications must treat external labels as text, never formulas.
        writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for v in row])
    return stream.getvalue().encode('utf-8-sig')


def xlsx_bytes(data, values=None):
    def column(number):
        result = ''
        while number:
            number, digit = divmod(number - 1, 26)
            result = chr(65 + digit) + result
        return result

    def sheet(values):
        body = []
        for index, row in enumerate(values, 1):
            cells = []
            for col, value in enumerate(row, 1):
                ref = f'{column(col)}{index}'
                if isinstance(value, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                else:
                    text = ''.join(c for c in str(value) if ord(c) >= 32 or c in '\t\n\r')
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>')
            body.append(f'<row r="{index}">{"".join(cells)}</row>')
        return '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="1" width="24" customWidth="1"/><col min="2" max="2" width="56" customWidth="1"/><col min="3" max="100" width="22" customWidth="1"/></cols><sheetData>' + ''.join(body) + '</sheetData></worksheet>'

    output = io.BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        archive.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/><sheet name="Filters" sheetId="2" r:id="rId2"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in (1, 2)) + '</Relationships>')
        archive.writestr('xl/worksheets/sheet1.xml', sheet(rows(data) if values is None else values))
        archive.writestr('xl/worksheets/sheet2.xml', sheet([['Filter', 'Value']] + [[k.replace('_', ' ').title(), str(v)] for k, v in data['filters'].items()]))
    return output.getvalue()
