import fs from 'node:fs/promises';
import path from 'node:path';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const input = path.resolve(process.argv[2]);
const output = path.dirname(input);
const data = JSON.parse(await fs.readFile(input, 'utf8'));
const wb = Workbook.create();
const a1 = (row, col) => {
  let label = '';
  while (col > 0) { const n = (col-1) % 26; label = String.fromCharCode(65+n)+label; col = Math.floor((col-1)/26); }
  return label+row;
};
function formatBase(s, endRow, endCol, headers) {
  s.showGridLines = false;
  const all = s.getRange(`A1:${a1(endRow,endCol)}`);
  all.format.font = {name:'Arial',size:10,color:'#151515'};
  all.format.rowHeight = 22;
  all.format.columnWidth = 13;
  all.format.verticalAlignment = 'center';
  all.format.horizontalAlignment = 'right';
  s.getRange(`A1:A${endRow}`).format.columnWidth = 14;
  s.getRange(`A1:A${endRow}`).format.horizontalAlignment = 'left';
  if (headers) {
    const head = s.getRange(`A1:${a1(headers,endCol)}`);
    head.format.fill = '#EEF2F6';
    head.format.font.bold = true;
    head.format.horizontalAlignment = 'center';
    head.format.wrapText = true;
  }
  s.freezePanes.freezeRows(headers);
  s.freezePanes.freezeColumns(1);
}
function addRegion(region, index) {
  const s = wb.worksheets.add(region.name);
  const rows = region.values.length, cols = region.values[0].length;
  const end = a1(rows, cols);
  const grid = s.getRange('A1:'+end);
  const literal = v => typeof v === 'string' && v.startsWith('=') ? "'"+v : v;
  grid.values = region.values.map(row => row.map(literal));
  s.showGridLines = false;
  s.tabColor = '#2D5274';
  grid.format.font = {name:'Arial', size:10, color:'#152F42'};
  grid.format.verticalAlignment = 'center';
  grid.format.horizontalAlignment = 'center';
  grid.format.rowHeight = 23;
  grid.format.columnWidth = 15;
  const spans = new Map(region.merges.map(m => [m.split(':')[0],m]));
  for (const m of region.merges) s.mergeCells(m);
  for (const cell of region.cells) {
    const block = s.getRange(spans.get(cell.address) || cell.address);
    const fmt = block.format;
    if (cell.fill) fmt.fill = cell.fill;
    if (cell.header) {
      fmt.fill = '#294E70';
      fmt.font.color = '#FFFFFF';
      fmt.font.bold = true;
    }
    if (typeof cell.value === 'number') {
      const mask = cell.raw.includes(',') ? '#,##0' : '0';
      block.setNumberFormat(mask + (cell.decimals ? '.'+'0'.repeat(cell.decimals) : ''));
      fmt.horizontalAlignment = 'right';
    } else if (cell.value) {
      fmt.font.bold = true;
      if (!spans.has(cell.address) && cell.value.length > 11) fmt.columnWidth = 21;
    }
    if (cell.review_reasons.length) {
      fmt.fill = '#FFD995';
      fmt.font.color = '#7C3508';
    }
  }
  const note = s.getRange(`A${rows+2}:${a1(rows+2,cols)}`);
  if (cols > 1) note.merge();
  note.values = [['来源  ' + data.source]];
  note.format.font = {name:'Arial',size:9,color:'#586C7C',italic:true};
  note.format.horizontalAlignment = 'left';
  return [s.name, 'A1:'+a1(rows+2,cols), 'preview-'+String(index+1).padStart(2,'0')+'.png'];
}

function addSingleGrid() {
  const sheet = wb.worksheets.add('原表');
  const flat = wb.worksheets.add('数据');
  const rows = data.values.length, cols = data.columns.length, headerRows = data.header_rows;
  sheet.getRange(`A1:${a1(rows,cols)}`).values = data.values;
  flat.getRange(`A1:${a1(rows-headerRows+1,cols)}`).values = [data.columns,...data.values.slice(headerRows)];
  formatBase(sheet, rows, cols, headerRows);
  formatBase(flat, rows-headerRows+1, cols, 1);
  sheet.tabColor = '#244A73';
  sheet.getRange(`A${headerRows+1}:${a1(rows,1)}`).format.font.bold = true;
  sheet.getRange(`A1:${a1(headerRows,cols)}`).format.rowHeight = 36;
  flat.getRange(`A1:${a1(1,cols)}`).format.rowHeight = 52;
  flat.getRange(`A1:${a1(1,cols)}`).format.fill = '#244A73';
  flat.getRange(`A1:${a1(1,cols)}`).format.font.color = '#FFFFFF';
  for (let row=headerRows; row<rows; row++) {
    const label = String(data.values[row][0] ?? '');
    if (/^[QH]|^20\d{2}$/.test(label)) {
      sheet.getRange(`A${row+1}:${a1(row+1,cols)}`).format.fill = '#EAF0F7';
    } else if ((row-headerRows)%2 === 1) {
      sheet.getRange(`A${row+1}:${a1(row+1,cols)}`).format.fill = '#F5F6F7';
    }
  }
  for (const cell of data.cells) {
    if (cell.row < headerRows) continue;
    const r = sheet.getRange(cell.address);
    const f = flat.getRange(a1(cell.row-headerRows+2,cell.column+1));
    if (typeof cell.value === 'number') {
      const format = cell.decimals ? '0.'+'0'.repeat(cell.decimals) : '0';
      r.setNumberFormat(format); f.setNumberFormat(format);
    }
    if (cell.review_reasons.length) { r.format.fill = '#FFF0C2'; f.format.fill = '#FFF0C2'; }
  }
  for (const merge of data.merges) sheet.mergeCells(merge);
  for (const col of [4,8,11,15,19,25]) {
    if (col>cols) continue;
    if (String(data.values[0][col-1]??'').includes('Spread') || col===11) {
      sheet.getRange(`${a1(headerRows+1,col)}:${a1(rows,col)}`).format.font.color = col===25 ? '#A000BE' : '#0000FF';
    }
  }
  // Source and OCR caveat live beside the input table, outside its data range.
  const noteCol = cols+2;
  sheet.getRange(a1(1,noteCol)).values = [[`来源：${data.source}`]];
  sheet.getRange(a1(2,noteCol)).values = [[`OCR 待复核：${data.review_count} 格；琥珀色标示。`]];
  sheet.getRange(a1(3,noteCol)).values = [['空白按原图保留；所有数值是截图识别值。']];
  sheet.getRange(`${a1(1,noteCol)}:${a1(3,noteCol)}`).format.columnWidth = 65;
  sheet.getRange(`${a1(1,noteCol)}:${a1(3,noteCol)}`).format.font = {name:'Arial',size:10,color:'#666666'};
  const table = flat.tables.add(`A1:${a1(rows-headerRows+1,cols)}`,true,'OCRData');
  return [['原表','A1:J12','preview-left.png'],['原表','R1:AA12','preview-right.png'],['原表','A24:J34','preview-bottom.png'],['数据','A1:H8','preview-data.png']];
}
const previews = data.sheets ? data.sheets.map(addRegion) : addSingleGrid();
wb.recalculate();
const inspections = [];
for (const [sheetName, range] of data.sheets ? previews : [['原表','A1:H8']]) {
  const result = await wb.inspect({kind:'table',sheetId:sheetName,range,include:'values,formulas',tableMaxRows:16,tableMaxCols:12,maxChars:5000});
  inspections.push(result.ndjson);
}
await fs.writeFile(path.join(output,'workbook-inspection.txt'), inspections.join('\n'));
const errors = await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!|#NULL!|#SPILL!|#CALC!',options:{useRegex:true,maxResults:10},maxChars:2000});
await fs.writeFile(path.join(output,'formula-check.txt'),errors.ndjson);
await (await SpreadsheetFile.exportXlsx(wb)).save(path.join(output,'table.xlsx'));
console.log('Exported table.xlsx');
if (process.argv.includes('--preview')) {
  for (const [s, range, file] of previews) {
    const png = await wb.render({sheetName:s,range,scale:1.5,format:'png'});
    await fs.writeFile(path.join(output,file), new Uint8Array(await png.arrayBuffer()));
  }
  console.log('Rendered worksheet previews');
}
