// GREENPRINT KTM dashboard (Person C)
// Reads data/cells.geojson. Columns per cell:
//   cell_id, pm25, pop_density, ndvi, space_area, (optional) score, top_species, reason, place
const DEMO_DATA = true;          // set to false once the real cells.geojson is in
const USE_ENGINE_SCORE = false;  // true = use the "score" column from the engine instead of the sliders
const AREA_NAME = 'Pilot area: Ratna Park – Tundikhel – New Road, Kathmandu';

const $ = id => document.getElementById(id);
const RAMPS = {
  score: ['#ffffcc', '#fed976', '#fd8d3c', '#e31a1c', '#800026'],
  pm25:  ['#f2f0f7', '#cbc9e2', '#9e9ac8', '#756bb1', '#54278f'],
  ndvi:  ['#f7fcb9', '#addd8e', '#41ab5d', '#238443', '#004529']
};
const LABEL = { score: 'Priority score', pm25: 'PM2.5 (µg/m³)', ndvi: 'Green cover (NDVI)' };

let data, layer, mode = 'score', selectedId = null, landmarks = [];
const cellLayers = {}, range = {};

// ---------- map ----------
const map = L.map('map', { zoomControl: false, zoomSnap: 0.25 });
L.control.zoom({ position: 'bottomleft' }).addTo(map);
const BASES = {
  light: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    { maxZoom: 19, attribution: '&copy; OpenStreetMap contributors' }),
  sat: L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    { maxZoom: 19, attribution: 'Imagery &copy; Esri' })
};
let base = BASES.light.addTo(map);

Promise.all([
  fetch('data/cells.geojson').then(r => r.json()),
  fetch('data/landmarks.json').then(r => r.json()).catch(() => [])
]).then(([json, lm]) => { data = json; landmarks = lm; init(); })
  .catch(err => toast('Could not load data (open the page with Live Server / python -m http.server). ' + err));

function toast(msg) { const t = $('toast'); t.textContent = msg; t.hidden = false; }

// ---------- helpers ----------
function hex2rgb(h) { return [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)); }
function colorAt(stops, t) {
  t = Math.max(0, Math.min(1, t));
  const x = t * (stops.length - 1), i = Math.min(Math.floor(x), stops.length - 2), f = x - i;
  const a = hex2rgb(stops[i]), b = hex2rgb(stops[i + 1]);
  return 'rgb(' + a.map((v, k) => Math.round(v + (b[k] - v) * f)).join(',') + ')';
}
const norm = (k, v) => (v - range[k].min) / ((range[k].max - range[k].min) || 1);
function buildRanges() {
  ['pm25', 'pop_density', 'ndvi', 'space_area'].forEach(k => {
    const v = data.features.map(f => f.properties[k]);
    range[k] = { min: Math.min(...v), max: Math.max(...v) };
  });
}
const avg = (k, list = data.features) => list.reduce((s, f) => s + f.properties[k], 0) / list.length;

// exact location helpers
function centerOf(f) { const b = L.geoJSON(f).getBounds().getCenter(); return { lat: b.lat, lon: b.lng }; }
function sizeOf(f) {
  const b = L.geoJSON(f).getBounds();
  return { w: Math.round(map.distance(b.getSouthWest(), b.getSouthEast())), h: Math.round(map.distance(b.getSouthWest(), b.getNorthWest())) };
}
function placeOf(f) {
  if (f.properties.place) return f.properties.place;       // real name from Person A, if provided
  const c = centerOf(f); let best = null, bd = Infinity;
  landmarks.forEach(l => { const d = map.distance([c.lat, c.lon], [l.lat, l.lon]); if (d < bd) { bd = d; best = l; } });
  if (!best) return '';
  return bd < 120 ? `At ${best.name}` : `${Math.round(bd / 10) * 10} m from ${best.name}`;
}
const gmaps = c => `https://www.google.com/maps/search/?api=1&query=${c.lat.toFixed(6)},${c.lon.toFixed(6)}`;

// ---------- scoring (demo version, runs in the browser) ----------
function weights() {
  const w = { pm25: +$('w-pm25').value, pop: +$('w-pop').value, green: +$('w-green').value, space: +$('w-space').value };
  $('v-pm25').textContent = w.pm25; $('v-pop').textContent = w.pop;
  $('v-green').textContent = w.green; $('v-space').textContent = w.space;
  const t = (w.pm25 + w.pop + w.green + w.space) || 1;
  return { pm25: w.pm25 / t, pop: w.pop / t, green: w.green / t, space: w.space / t };
}
function computeScores() {
  const w = weights();
  data.features.forEach(f => {
    const p = f.properties;
    if (!(USE_ENGINE_SCORE && typeof p.score === 'number')) {
      p.score = w.pm25 * norm('pm25', p.pm25) + w.pop * norm('pop_density', p.pop_density) +
                w.green * (1 - norm('ndvi', p.ndvi)) + w.space * norm('space_area', p.space_area);
    }
  });
  const s = data.features.map(f => f.properties.score);
  range.score = { min: Math.min(...s), max: Math.max(...s) };
  [...data.features].sort((a, b) => b.properties.score - a.properties.score)
    .forEach((f, i) => { f.properties.rank = i + 1; });
}

// ---------- drawing ----------
function tFor(p) {
  if (mode === 'pm25') return norm('pm25', p.pm25);
  if (mode === 'ndvi') return norm('ndvi', p.ndvi);
  return norm('score', p.score);
}
function styleFor(f) {
  const sel = f.properties.cell_id === selectedId, t = tFor(f.properties);
  return { color: sel ? '#052e16' : '#ffffff', weight: sel ? 3 : 0.8, opacity: sel ? 1 : 0.55,
           fillOpacity: 0.18 + 0.55 * t, fillColor: colorAt(RAMPS[mode], t) };
}
function popupHtml(f) {
  const p = f.properties, c = centerOf(f), s = sizeOf(f);
  return `<div class="pop">
    <div class="pop-h"><b>Cell ${p.cell_id}</b><span class="pill">Rank #${p.rank} of ${data.features.length}</span></div>
    <div class="pop-place">${placeOf(f)} · ${s.w} × ${s.h} m</div>
    <div class="pop-grid">
      <div><small>Priority score</small><b>${p.score.toFixed(2)}</b></div>
      <div><small>PM2.5</small><b>${p.pm25} µg/m³</b></div>
      <div><small>Population density</small><b>${p.pop_density.toLocaleString()}</b></div>
      <div><small>Green cover (NDVI)</small><b>${p.ndvi}</b></div>
      <div><small>Available space</small><b>${p.space_area.toLocaleString()} m²</b></div>
    </div>
    <div class="pop-sp"><small>Recommended planting</small><b>${p.top_species || 'Not available yet'}</b><span>${p.reason || ''}</span></div>
    <div class="pop-loc">📍 ${c.lat.toFixed(5)}, ${c.lon.toFixed(5)} ·
      <a href="${gmaps(c)}" target="_blank" rel="noopener">Open in Google Maps</a> ·
      <button onclick="navigator.clipboard.writeText('${c.lat.toFixed(6)}, ${c.lon.toFixed(6)}');this.textContent='Copied'">Copy</button></div>
  </div>`;
}
function draw() {
  layer = L.geoJSON(data, {
    style: styleFor,
    onEachFeature: (f, lyr) => {
      cellLayers[f.properties.cell_id] = lyr;
      lyr.bindPopup(() => popupHtml(f), { maxWidth: 300 });
      lyr.on('mouseover', () => { lyr.setStyle({ weight: 2.5, color: '#052e16', opacity: 1 }); lyr.bringToFront(); });
      lyr.on('mouseout', () => lyr.setStyle(styleFor(f)));
      lyr.on('click', () => { selectedId = f.properties.cell_id; restyle(); });
    }
  }).addTo(map);
  map.on('popupclose', () => { selectedId = null; restyle(); });
}
function restyle() { layer.setStyle(styleFor); }

// ---------- panels ----------
function renderStats() {
  $('s-cells').textContent = data.features.length.toLocaleString();
  $('s-pm').textContent = avg('pm25').toFixed(0);
  $('s-ndvi').textContent = avg('ndvi').toFixed(2);
  $('areaLabel').textContent = AREA_NAME;
}
function topN(n = 10) { return data.features.filter(f => f.properties.rank <= n).sort((a, b) => a.properties.rank - b.properties.rank); }
function renderTop10() {
  const ol = $('top10'); ol.innerHTML = '';
  topN().forEach(f => {
    const p = f.properties, li = document.createElement('li');
    li.innerHTML = `<span class="rank">${p.rank}</span>
      <div class="li-main"><b>Cell ${p.cell_id}</b><small>${placeOf(f)}</small>
      <small>PM2.5 ${p.pm25} · NDVI ${p.ndvi} · ${p.space_area.toLocaleString()} m² free</small>
      <div class="bar"><i style="width:${Math.round(norm('score', p.score) * 100)}%"></i></div></div>`;
    li.onclick = () => {
      const l = cellLayers[p.cell_id];
      map.fitBounds(l.getBounds(), { maxZoom: 18, paddingBottomRight: window.innerWidth > 860 ? [380, 0] : [0, 0] });
      selectedId = p.cell_id; restyle(); l.openPopup();
    };
    ol.appendChild(li);
  });
}
function renderLegend() {
  $('legend').innerHTML = `<b>${LABEL[mode]}</b>
    <div class="grad" style="background:linear-gradient(90deg,${RAMPS[mode].join(',')})"></div>
    <div class="ends"><span>low</span><span>high</span></div>`;
}

// ---------- random vs GREENPRINT ----------
let randomPick = null;
function pickRandom(n = 10) { return [...data.features].sort(() => Math.random() - 0.5).slice(0, n); }
function renderCompare() {
  const g = topN(), r = randomPick || pickRandom(), expAvg = k => avg(k);
  const metrics = [
    { k: 'pm25', name: 'Avg PM2.5', unit: ' µg/m³', fmt: v => v.toFixed(1), good: 'high' },
    { k: 'pop_density', name: 'People nearby', unit: '', fmt: v => Math.round(v).toLocaleString(), good: 'high' },
    { k: 'ndvi', name: 'Existing green', unit: '', fmt: v => v.toFixed(2), good: 'low' },
    { k: 'space_area', name: 'Free space (m²)', unit: '', fmt: v => Math.round(v).toLocaleString(), good: 'high' }
  ];
  $('compare').innerHTML = metrics.map(m => {
    const gv = avg(m.k, g), rv = avg(m.k, r), mx = Math.max(gv, rv) || 1;
    const up = m.good === 'high' ? (gv / rv - 1) * 100 : (1 - gv / rv) * 100;
    const label = m.good === 'low' ? 'less green than random picks' : 'higher than random picks';
    return `<div class="cmp"><h4>${m.name}</h4>
      <div class="row"><span>GREENPRINT</span><div class="track"><i class="g" style="width:${gv / mx * 100}%"></i></div><b>${m.fmt(gv)}</b></div>
      <div class="row"><span>Random 10</span><div class="track"><i class="r" style="width:${rv / mx * 100}%"></i></div><b>${m.fmt(rv)}</b></div>
      <span class="up">${up >= 0 ? '+' : ''}${up.toFixed(0)}% ${label}</span></div>`;
  }).join('');
  $('rollNote').textContent = 'Random 10 = cells ' + r.map(f => f.properties.cell_id).sort((a, b) => a - b).join(', ');
}
function refresh() { computeScores(); restyle(); renderTop10(); renderCompare(); }

// ---------- start ----------
function init() {
  buildRanges(); computeScores(); draw(); renderStats(); renderTop10(); renderLegend(); renderCompare();
  const b = layer.getBounds();
  map.fitBounds(b, { paddingBottomRight: window.innerWidth > 860 ? [380, 0] : [0, 0], padding: [20, 20] });
  map.setMaxBounds(b.pad(0.8));
  $('demoBadge').hidden = !DEMO_DATA;
}

// ---------- controls ----------
['w-pm25', 'w-pop', 'w-green', 'w-space'].forEach(id => $(id).addEventListener('input', () => data && refresh()));
$('layerSwitch').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  mode = b.dataset.layer;
  document.querySelectorAll('#layerSwitch button').forEach(x => x.classList.toggle('active', x === b));
  restyle(); renderLegend();
});
$('baseSwitch').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  map.removeLayer(base); base = BASES[b.dataset.base].addTo(map); base.bringToBack();
  document.querySelectorAll('#baseSwitch button').forEach(x => x.classList.toggle('active', x === b));
});
$('tuneBtn').onclick = () => { $('tune').hidden = !$('tune').hidden; };
document.querySelectorAll('.presets button').forEach(b => b.onclick = () => {
  const [a, c, d, e] = b.dataset.p.split(',');
  $('w-pm25').value = a; $('w-pop').value = c; $('w-green').value = d; $('w-space').value = e;
  if (data) refresh();
});
$('reroll').onclick = () => { randomPick = pickRandom(); renderCompare(); };
weights();
