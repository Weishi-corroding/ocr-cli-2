"""Portable XLSX export using only stdlib OOXML when Artifact Tool is absent."""
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZipFile, ZIP_DEFLATED

def export(data, path):
    from table_ocr import column_name
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    if 'sheets' in data:
        sheets = [(region['name'], region, region['values'], 0, False) for region in data['sheets']]
    else:
        hdr = data['header_rows']
        sheets = [('原表',data,data['values'],hdr,False),
                  ('数据',data,[data['columns']]+data['values'][hdr:],1,True)]
    formats = ['0', '0.0','0.00','0.000','0.0000','0.00000','0.000000']
    numfmts = ''.join(f'<numFmt numFmtId="{164+i}" formatCode="{f}"/>' for i,f in enumerate(formats))
    # 0 default, 1 header, 2-8 numeric, 9-15 numeric review, 16 text review.
    xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>', '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>']
    for fill in [0,3]:
        xfs += [f'<xf numFmtId="{164+i}" fontId="0" fillId="{fill}" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>' for i in range(7)]
    xfs += ['<xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0"/>']
    styles = f'''<styleSheet xmlns="{ns}"><numFmts count="7">{numfmts}</numFmts><fonts count="2"><font><sz val="10"/><name val="Arial"/></font><font><b/><sz val="10"/><name val="Arial"/></font></fonts><fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFEEF2F6"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFFFF0C2"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="{len(xfs)}">{''.join(xfs)}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    def sheet_xml(region, values, header, flat):
        cells = {(c['row'],c['column']):c for c in region['cells']}
        width = len(values[0])
        colwidth = 21 if 'sheets' in data else 15
        pane = (f'<pane xSplit="1" ySplit="{header}" topLeftCell="B{header+1}" activePane="bottomRight" state="frozen"/>'
                if header else '')
        records=[]
        for r,row in enumerate(values):
            output=[]
            for c,value in enumerate(row):
                if value is None: continue
                address=column_name(c+1)+str(r+1)
                cell=cells.get((r+hdr-1 if flat and r else r,c),{})
                style=1 if r<header or cell.get('header') else 0
                if isinstance(value,(int,float)):
                    decimals=min(cell.get('decimals') or 0,6)
                    style=(9 if cell.get('review_reasons') else 2)+decimals
                    output.append(f'<c r="{address}" s="{style}"><v>{value}</v></c>')
                else:
                    if r>=header and cell.get('review_reasons'): style=16
                    output.append(f'<c r="{address}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>')
            records.append(f'<row r="{r+1}" ht="{48 if flat and r==0 else 22}" customHeight="1">{"".join(output)}</row>')
        merges='' if flat else ''.join(f'<mergeCell ref="{escape(m)}"/>' for m in region.get('merges',[]))
        merge_xml=f'<mergeCells count="{len(region.get("merges",[]))}">{merges}</mergeCells>' if merges else ''
        last=column_name(width)+str(len(values))
        filt=f'<autoFilter ref="A1:{last}"/>' if flat else ''
        return f'''<worksheet xmlns="{ns}"><dimension ref="A1:{last}"/><sheetViews><sheetView workbookViewId="0" showGridLines="0">{pane}</sheetView></sheetViews><cols><col min="1" max="{width}" width="{colwidth}" customWidth="1"/></cols><sheetData>{''.join(records)}</sheetData>{filt}{merge_xml}</worksheet>'''
    contents='''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'''+''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,len(sheets)+1))+'</Types>'
    relns='http://schemas.openxmlformats.org/package/2006/relationships'
    docns='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    with ZipFile(Path(path),'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',contents)
        z.writestr('_rels/.rels',f'<Relationships xmlns="{relns}"><Relationship Id="rId1" Type="{docns}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        tags, links = [], []
        for i, (name,region,values,header,flat) in enumerate(sheets,1):
            tags.append(f'<sheet name={quoteattr(name)} sheetId="{i}" r:id="rId{i}"/>')
            links.append(f'<Relationship Id="rId{i}" Type="{docns}/worksheet" Target="worksheets/sheet{i}.xml"/>')
            z.writestr(f'xl/worksheets/sheet{i}.xml',sheet_xml(region,values,header,flat))
        links.append(f'<Relationship Id="styles" Type="{docns}/styles" Target="styles.xml"/>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}" xmlns:r="{docns}"><sheets>{"".join(tags)}</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{relns}">{"".join(links)}</Relationships>')
        z.writestr('xl/styles.xml',styles)
