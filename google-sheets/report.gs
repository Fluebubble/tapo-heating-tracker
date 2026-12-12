/**
 * @OnlyCurrentDoc  — limits the script to this one spreadsheet (no access to other files).
 */
/**
 * Google Sheets report for tapo-heating-tracker.
 *
 * Paste into Extensions → Apps Script of a Google Sheet, set CONFIG.token, run `setup` once
 * (authorize), done: the sheet refreshes itself every hour from the server's /api/report.
 * Sheets: "Сводка" (months, forecast, neighbour share, meter), "Дни" (all daily rows) and one
 * sheet per month with a day × heater table and charts.
 */
const CONFIG = {
  url: 'https://strom.trots.stream/api/report',
  token: 'PASTE_REPORT_TOKEN_HERE',
};

const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь',
  'Октябрь', 'Ноябрь', 'Декабрь'];
const COLORS = { 'Спальня': '#3b82f6', 'Алик': '#a855f7', 'Кухня': '#f97316', 'Туалет': '#22c55e' };
const HEADER_BG = '#1e293b';

function onOpen() {
  SpreadsheetApp.getUi().createMenu('⚡ Strom').addItem('Обновить сейчас', 'refresh').addToUi();
}

/** Run once: creates the hourly trigger and fills the sheet. */
function setup() {
  ScriptApp.getProjectTriggers().forEach((t) => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('refresh').timeBased().everyHours(1).create();
  refresh();
}

function refresh() {
  const res = UrlFetchApp.fetch(CONFIG.url + '?token=' + encodeURIComponent(CONFIG.token), { muteHttpExceptions: true });
  if (res.getResponseCode() !== 200) throw new Error('Server answered ' + res.getResponseCode());
  const data = JSON.parse(res.getContentText());
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const heaters = data.heaters.map((h) => h.name);
  writeDays(ss, data);
  const months = groupByMonth(data.days);
  writeSummary(ss, data, heaters, months);
  Object.keys(months).sort().forEach((key) => writeMonth(ss, key, months[key], heaters));
  orderSheets(ss, Object.keys(months).sort().reverse());
}

// ---------- helpers ----------
function sheet(ss, name) {
  return ss.getSheetByName(name) || ss.insertSheet(name);
}

function reset(sh) {
  const filter = sh.getFilter();
  if (filter) filter.remove();
  sh.getCharts().forEach((c) => sh.removeChart(c));
  sh.clear();
  sh.getBandings().forEach((b) => b.remove());
}

function header(sh, row, col, values) {
  sh.getRange(row, col, 1, values.length).setValues([values])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(HEADER_BG);
}

function monthKey(iso) { return iso.slice(0, 7); }
function monthTitle(key) { return MONTHS[Number(key.slice(5, 7)) - 1] + ' ' + key.slice(0, 4); }
function toDate(iso) { const p = iso.split('-'); return new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2])); }

function groupByMonth(days) {
  const out = {};
  days.forEach((d) => { (out[monthKey(d.date)] = out[monthKey(d.date)] || []).push(d); });
  return out;
}

function sum(arr, f) { return arr.reduce((a, x) => a + (f(x) || 0), 0); }

// ---------- sheets ----------
function writeDays(ss, data) {
  const sh = sheet(ss, 'Дни');
  reset(sh);
  const head = ['Дата', 'Батарея', 'кВт·ч', '€', 'Цена €/кВт·ч', 'Улица Ø °C', 'Улица мин', 'Улица макс',
    'Градусо-день', 'кВт·ч на ГД', 'Задано °C', 'Режим', 'Комната °C', 'Часов с данными'];
  header(sh, 1, 1, head);
  const rows = data.days.slice().reverse().map((d) => [toDate(d.date), d.heater, d.kwh, d.cost, d.price, d.out_avg,
    d.out_min, d.out_max, d.hdd, d.kwh_per_hdd, d.set_c, d.mode || '', d.room_c, d.hours]);
  if (rows.length) {
    sh.getRange(2, 1, rows.length, head.length).setValues(rows);
    sh.getRange(2, 1, rows.length, 1).setNumberFormat('dd.mm.yyyy');
    sh.getRange(2, 3, rows.length, 1).setNumberFormat('0.00');
    sh.getRange(2, 4, rows.length, 1).setNumberFormat('0.00 €');
    sh.getRange(1, 1, rows.length + 1, head.length).applyRowBanding(SpreadsheetApp.BandingTheme.LIGHT_GREY, true, false);
    sh.getRange(1, 1, rows.length + 1, head.length).createFilter();
  }
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, head.length);
}

function writeSummary(ss, data, heaters, months) {
  const sh = sheet(ss, 'Сводка');
  reset(sh);
  sh.getRange('A1').setValue('⚡ Электричество на отопление').setFontSize(16).setFontWeight('bold');
  sh.getRange('A2').setValue('Обновлено: ' + data.generated_at.replace('T', ' ').slice(0, 16)).setFontColor('#64748b');

  // forecast
  const f = data.forecast;
  header(sh, 4, 1, ['Прогноз на текущий месяц', '']);
  const fc = [
    ['Уже потрачено, кВт·ч', f.month_kwh],
    ['Уже потрачено, €', f.month_eur],
    ['Прогноз к концу месяца, кВт·ч', f.forecast_kwh],
    ['Прогноз к концу месяца, €', f.forecast_eur],
    ['+ Grundpreis, €', f.base_eur],
    ['Итого прогноз, €', f.forecast_eur + f.base_eur],
    ['Осталось дней', f.days_left],
  ];
  sh.getRange(5, 1, fc.length, 2).setValues(fc);
  sh.getRange(5, 2, fc.length, 1).setNumberFormat('0.0');
  [6, 8, 9, 10].forEach((r) => sh.getRange(r, 2).setNumberFormat('0.00 €'));

  // months × heaters
  const keys = Object.keys(months).sort();
  const startRow = 14;
  const head = ['Месяц'].concat(heaters.map((h) => h + ', кВт·ч'), ['Всего кВт·ч'], heaters.map((h) => h + ', €'),
    ['Всего €', 'Улица Ø °C', 'Дней']);
  header(sh, startRow - 1, 1, ['По месяцам']);
  header(sh, startRow, 1, head);
  const rows = keys.map((k) => {
    const items = months[k];
    const kwh = heaters.map((h) => sum(items.filter((x) => x.heater === h), (x) => x.kwh));
    const eur = heaters.map((h) => sum(items.filter((x) => x.heater === h), (x) => x.cost));
    const byDay = {};
    items.forEach((x) => { if (x.out_avg !== null) byDay[x.date] = x.out_avg; });
    const temps = Object.values(byDay);
    return [monthTitle(k)].concat(kwh, [sum(kwh, (x) => x)], eur, [sum(eur, (x) => x),
      temps.length ? temps.reduce((a, b) => a + b, 0) / temps.length : '', Object.keys(byDay).length]);
  });
  if (rows.length) {
    sh.getRange(startRow + 1, 1, rows.length, head.length).setValues(rows);
    sh.getRange(startRow + 1, 2, rows.length, heaters.length + 1).setNumberFormat('0.0');
    sh.getRange(startRow + 1, heaters.length + 3, rows.length, heaters.length + 1).setNumberFormat('0.00 €');
    sh.getRange(startRow + 1, 2 * heaters.length + 4, rows.length, 1).setNumberFormat('0.0');
  }

  // neighbour share
  let r = startRow + rows.length + 3;
  const shared = data.heaters.filter((h) => h.shared_with).map((h) => h.name);
  if (shared.length) {
    header(sh, r, 1, ['Доля соседа (' + shared.join(', ') + ')', 'кВт·ч', '€', '% расхода батарей']);
    keys.forEach((k, i) => {
      const items = months[k];
      const mine = items.filter((x) => shared.indexOf(x.heater) >= 0);
      const all = sum(items, (x) => x.kwh);
      sh.getRange(r + 1 + i, 1, 1, 4).setValues([[monthTitle(k), sum(mine, (x) => x.kwh), sum(mine, (x) => x.cost),
        all ? sum(mine, (x) => x.kwh) / all : 0]]);
    });
    sh.getRange(r + 1, 2, keys.length, 1).setNumberFormat('0.0');
    sh.getRange(r + 1, 3, keys.length, 1).setNumberFormat('0.00 €');
    sh.getRange(r + 1, 4, keys.length, 1).setNumberFormat('0%');
    r += keys.length + 3;
  }

  // meter readings
  header(sh, r, 1, ['Счётчик: период', 'Всего кВт·ч', 'Батареи кВт·ч', 'Доля батарей']);
  if (data.meter.length < 2) {
    sh.getRange(r + 1, 1).setValue('Нужно минимум два показания (бот → 🧮 Счётчик).').setFontColor('#64748b');
    r += 3;
  } else {
    for (let i = 1; i < data.meter.length; i++) {
      const a = data.meter[i - 1], b = data.meter[i];
      const heat = sum(data.days.filter((x) => x.date >= a.date && x.date <= b.date), (x) => x.kwh);
      const total = b.kwh - a.kwh;
      sh.getRange(r + i, 1, 1, 4).setValues([[a.date + ' – ' + b.date, total, heat, total > 0 ? heat / total : '']]);
    }
    sh.getRange(r + 1, 4, data.meter.length - 1, 1).setNumberFormat('0%');
    r += data.meter.length + 2;
  }

  // tariffs
  header(sh, r, 1, ['Тариф с', '€/кВт·ч', 'Grundpreis €/мес']);
  data.tariffs.forEach((t, i) => sh.getRange(r + 1 + i, 1, 1, 3).setValues([[toDate(t.since), t.price, t.base_month]]));
  if (data.tariffs.length) sh.getRange(r + 1, 1, data.tariffs.length, 1).setNumberFormat('dd.mm.yyyy');

  // chart: € per month by heater
  if (rows.length) {
    const eurRange = sh.getRange(startRow, heaters.length + 3, rows.length + 1, heaters.length);
    const chart = sh.newChart().setChartType(Charts.ChartType.COLUMN)
      .addRange(sh.getRange(startRow, 1, rows.length + 1, 1)).addRange(eurRange)
      .setOption('isStacked', true).setOption('title', '€ по месяцам и батареям')
      .setOption('colors', heaters.map((h) => COLORS[h] || '#64748b'))
      .setOption('legend', { position: 'bottom' })
      .setPosition(3, 5, 0, 0).setOption('width', 620).setOption('height', 300)
      .build();
    sh.insertChart(chart);
  }
  sh.autoResizeColumns(1, head.length);
  sh.setColumnWidth(1, 230);
}

function writeMonth(ss, key, items, heaters) {
  const sh = sheet(ss, monthTitle(key));
  reset(sh);
  const dates = Array.from(new Set(items.map((x) => x.date))).sort();
  const head = ['Дата'].concat(heaters, ['Всего кВт·ч', '€', 'Улица Ø °C']);
  header(sh, 1, 1, head);
  const rows = dates.map((d) => {
    const day = items.filter((x) => x.date === d);
    const kwh = heaters.map((h) => sum(day.filter((x) => x.heater === h), (x) => x.kwh));
    const out = day.find((x) => x.out_avg !== null);
    return [toDate(d)].concat(kwh, [sum(kwh, (x) => x), sum(day, (x) => x.cost), out ? out.out_avg : '']);
  });
  const n = rows.length;
  sh.getRange(2, 1, n, head.length).setValues(rows);
  sh.getRange(2, 1, n, 1).setNumberFormat('dd.mm');
  sh.getRange(2, 2, n, heaters.length + 1).setNumberFormat('0.0');
  sh.getRange(2, heaters.length + 3, n, 1).setNumberFormat('0.00 €');
  // totals row
  const totalRow = n + 2;
  sh.getRange(totalRow, 1).setValue('Итого').setFontWeight('bold');
  for (let c = 2; c <= heaters.length + 3; c++) {
    const col = sh.getRange(2, c, n, 1).getA1Notation();
    sh.getRange(totalRow, c).setFormula('=SUM(' + col + ')').setFontWeight('bold');
  }
  sh.getRange(totalRow, 2, 1, heaters.length + 1).setNumberFormat('0.0');
  sh.getRange(totalRow, heaters.length + 3).setNumberFormat('0.00 €');
  sh.getRange(1, 1, n + 1, head.length).applyRowBanding(SpreadsheetApp.BandingTheme.LIGHT_GREY, true, false);
  sh.setFrozenRows(1);
  sh.autoResizeColumns(1, head.length);

  // combo chart: stacked kWh by heater + outdoor temperature on the right axis
  const series = {};
  heaters.forEach((h, i) => { series[i] = { type: 'bars', color: COLORS[h] || '#64748b', targetAxisIndex: 0 }; });
  series[heaters.length] = { type: 'line', color: '#0f172a', targetAxisIndex: 1, lineWidth: 2 };
  const combo = sh.newChart().setChartType(Charts.ChartType.COMBO)
    .addRange(sh.getRange(1, 1, n + 1, 1))
    .addRange(sh.getRange(1, 2, n + 1, heaters.length))
    .addRange(sh.getRange(1, heaters.length + 4, n + 1, 1))
    .setOption('isStacked', true)
    .setOption('series', series)
    .setOption('vAxes', { 0: { title: 'кВт·ч' }, 1: { title: 'улица °C' } })
    .setOption('title', 'Расход по дням и погода — ' + monthTitle(key))
    .setOption('legend', { position: 'bottom' })
    .setOption('width', 760).setOption('height', 360)
    .setPosition(1, head.length + 2, 0, 0)
    .build();
  sh.insertChart(combo);

  // pie: share of each heater (from a small helper table under the main one)
  const pieRow = totalRow + 3;
  header(sh, pieRow, 1, ['Батарея', 'кВт·ч за месяц']);
  heaters.forEach((h, i) => {
    const col = sh.getRange(2, 2 + i, n, 1).getA1Notation();
    sh.getRange(pieRow + 1 + i, 1, 1, 2).setValues([[h, '=SUM(' + col + ')']]);
  });
  sh.getRange(pieRow + 1, 2, heaters.length, 1).setNumberFormat('0.0');
  const pie = sh.newChart().setChartType(Charts.ChartType.PIE)
    .addRange(sh.getRange(pieRow, 1, heaters.length + 1, 2))
    .setOption('title', 'Доля батарей, кВт·ч')
    .setOption('colors', heaters.map((h) => COLORS[h] || '#64748b'))
    .setOption('pieHole', 0.4)
    .setOption('width', 420).setOption('height', 300)
    .setPosition(20, head.length + 2, 0, 0)
    .build();
  sh.insertChart(pie);
}

function orderSheets(ss, monthKeys) {
  const order = ['Сводка'].concat(monthKeys.map(monthTitle), ['Дни']);
  order.forEach((name, i) => {
    const sh = ss.getSheetByName(name);
    if (sh) { ss.setActiveSheet(sh); ss.moveActiveSheet(i + 1); }
  });
  const def = ss.getSheetByName('Sheet1') || ss.getSheetByName('Лист1') || ss.getSheetByName('Аркуш1');
  if (def && ss.getSheets().length > 1) ss.deleteSheet(def);
  ss.setActiveSheet(ss.getSheetByName('Сводка'));
}
