// ===== SET PACK: Topic-matched Dusk Cinema Worlds & Animated Vector Graphics =====
// Follows the Dusk Cinema palette (#3F3480, #7A56A0, #FF8F7A, #FFC66E, #55D6CC, #1D1536)

function drawTechBackdrop(x, t, titleText = '', th = null) {
  const T = Object.assign({
    wall_top: '#1A1336', wall_bot: '#472B66', sky_top: '#3F3480', sky_bot: '#FF8F7A',
    floor_top: '#3D2C5C', accent: '#FFC66E', accent2: '#55D6CC'
  }, th || window.FILM_THEME || {});
  let g = x.createLinearGradient(0, -1400, 0, 1100);
  g.addColorStop(0, T.wall_top);
  g.addColorStop(1, T.wall_bot);
  x.fillStyle = g;
  x.fillRect(-1400, -1600, W + 3800, 3200);

  // Overhead studio twilight sky clerestory window
  x.save();
  x.fillStyle = T.floor_top;
  x.fillRect(280, -120, 1360, 210);
  const wg = x.createLinearGradient(0, -120, 0, 90);
  wg.addColorStop(0, T.sky_top);
  wg.addColorStop(1, T.sky_bot);
  x.fillStyle = wg;
  x.fillRect(300, -100, 1320, 170);
  x.fillStyle = T.wall_top;
  for (let gx = 480; gx < 1600; gx += 220) x.fillRect(gx, -105, 14, 180);
  x.restore();

  // Warm suspended softbox light cones
  for (const lx of [520, 960, 1400]) {
    x.fillStyle = '#1C1432';
    x.fillRect(lx - 5, -900, 10, 980);
    x.beginPath();
    x.roundRect(lx - 72, 76, 144, 24, 8);
    x.fill();
    const lg = x.createLinearGradient(0, 100, 0, 680);
    lg.addColorStop(0, 'rgba(255,214,150,.18)');
    lg.addColorStop(1, 'rgba(255,190,130,0)');
    x.fillStyle = lg;
    x.beginPath();
    x.moveTo(lx - 66, 100);
    x.lineTo(lx + 66, 100);
    x.lineTo(lx + 240, 740);
    x.lineTo(lx - 240, 740);
    x.closePath();
    x.fill();
  }

  // Side server / hardware racks with gentle pulsing dusk LEDs
  for (const rx of [160, 1620]) {
    x.fillStyle = '#1D1538';
    x.beginPath();
    x.roundRect(rx, 150, 150, 610, 14);
    x.fill();
    x.strokeStyle = '#382B64';
    x.lineWidth = 4;
    x.strokeRect(rx + 8, 162, 134, 586);
    for (let j = 0; j < 8; j++) {
      const sy = 185 + j * 68;
      x.fillStyle = '#140F2B';
      x.fillRect(rx + 20, sy, 110, 44);
      const on = Math.sin(t * 3.5 + j * 1.1 + rx) > -0.2;
      x.fillStyle = on ? (j % 3 === 0 ? '#55D6CC' : '#FFC66E') : '#3D2F60';
      x.beginPath();
      x.arc(rx + 36, sy + 22, 5, 0, 7);
      x.fill();
      x.fillStyle = 'rgba(248,233,204,.22)';
      x.fillRect(rx + 52, sy + 18, 64, 7);
    }
  }

  // Reflective slate floor at y = 760
  const fg = x.createLinearGradient(0, 760, 0, 1600);
  fg.addColorStop(0, '#3D2C5C');
  fg.addColorStop(0.35, '#251B40');
  fg.addColorStop(1, '#120C22');
  x.fillStyle = fg;
  x.fillRect(-1400, 760, W + 3800, 1400);
  x.fillStyle = 'rgba(255,204,150,.18)';
  x.fillRect(-1400, 756, W + 3800, 6);
  x.strokeStyle = 'rgba(20,12,38,.42)';
  x.lineWidth = 3;
  for (let i = -8; i < 20; i++) {
    x.beginPath();
    x.moveTo(960 + i * 160, 762);
    x.lineTo(960 + i * 320, 1500);
    x.stroke();
  }

  // Subtle ambient title eyebrow on top border away from display
  if (titleText) {
    x.save();
    x.fillStyle = 'rgba(248,233,204,.38)';
    x.font = '700 20px "Segoe UI",Arial,sans-serif';
    x.textAlign = 'center';
    x.fillText(String(titleText).slice(0, 42).toUpperCase(), 960, 44);
    x.restore();
  }
}

function drawTopicDisplay(x, mode, cx, cy, w, h, t, labels = [], prog = 0.5) {
  // Frosted dusk holographic glass stage panel
  const x0 = cx - w / 2, y0 = cy - h / 2;
  x.save();
  // Ambient soft halo behind display
  const hg = x.createRadialGradient(cx, cy, w * 0.1, cx, cy, w * 0.72);
  hg.addColorStop(0, 'rgba(85,214,204,.22)');
  hg.addColorStop(0.55, 'rgba(201,107,176,.12)');
  hg.addColorStop(1, 'rgba(18,10,28,0)');
  x.fillStyle = hg;
  x.fillRect(x0 - 120, y0 - 120, w + 240, h + 240);

  // Dark translucent glass slab (clean, zero chunky white boxes)
  const pg = x.createLinearGradient(x0, y0, x0, y0 + h);
  pg.addColorStop(0, 'rgba(28,20,52,.92)');
  pg.addColorStop(1, 'rgba(18,13,36,.95)');
  x.fillStyle = pg;
  x.beginPath();
  x.roundRect(x0, y0, w, h, 24);
  x.fill();
  x.strokeStyle = 'rgba(255,198,110,.38)';
  x.lineWidth = 4;
  x.stroke();

  // Subtle internal grid lines
  x.strokeStyle = 'rgba(122,86,160,.16)';
  x.lineWidth = 1.5;
  for (let gx = x0 + 60; gx < x0 + w - 20; gx += 60) {
    x.beginPath(); x.moveTo(gx, y0 + 20); x.lineTo(gx, y0 + h - 20); x.stroke();
  }
  for (let gy = y0 + 60; gy < y0 + h - 20; gy += 60) {
    x.beginPath(); x.moveTo(x0 + 20, gy); x.lineTo(x0 + w - 20, gy); x.stroke();
  }

  const kw = (labels && labels.length) ? labels : ['INPUT', 'STAGE', 'OUTPUT'];
  const lblCol = '#F8E9CC';

  if (mode === 'triangle') {
    // Rotating/tessellated 3D wireframe triangles + raster scanline beam
    const rot = t * 0.75;
    const sc = Math.min(w, h) * 0.34;
    const pts = [];
    for (let i = 0; i < 6; i++) {
      const a = rot + (i / 6) * Math.PI * 2;
      const r = sc * (i % 2 === 0 ? 1.0 : 0.62);
      pts.push([cx + Math.cos(a) * r * 1.15, cy - 16 + Math.sin(a) * r * 0.85]);
    }
    const center = [cx + Math.sin(t * 1.4) * 18, cy - 16 + Math.cos(t * 1.1) * 12];
    const cols = ['rgba(255,143,122,.34)', 'rgba(85,214,204,.32)', 'rgba(255,198,110,.32)', 'rgba(201,107,176,.32)'];
    for (let i = 0; i < 6; i++) {
      const p1 = pts[i], p2 = pts[(i + 1) % 6];
      x.fillStyle = cols[i % cols.length];
      x.beginPath(); x.moveTo(center[0], center[1]); x.lineTo(p1[0], p1[1]); x.lineTo(p2[0], p2[1]); x.closePath(); x.fill();
      x.strokeStyle = i % 2 === 0 ? '#55D6CC' : '#FFC66E';
      x.lineWidth = 3;
      x.stroke();
    }
    // Raster scanline sweeping over mesh
    const scanY = y0 + 52 + ((t * 110) % (h - 110));
    x.strokeStyle = 'rgba(255,214,150,.75)';
    x.lineWidth = 3;
    x.beginPath(); x.moveTo(x0 + 36, scanY); x.lineTo(x0 + w - 36, scanY); x.stroke();
    // Pulsing vertices
    for (const p of [...pts, center]) {
      x.fillStyle = '#FF6B5E';
      x.beginPath(); x.arc(p[0], p[1], 7, 0, 7); x.fill();
      x.fillStyle = '#F8E9CC';
      x.beginPath(); x.arc(p[0], p[1], 3, 0, 7); x.fill();
    }
  } else if (mode === 'chip') {
    // Silicon processor die + animated signal traces
    const dw = 156, dh = 156;
    x.strokeStyle = '#55D6CC';
    x.lineWidth = 4;
    for (let i = -3; i <= 3; i++) {
      const off = i * 28;
      x.beginPath(); x.moveTo(cx - dw / 2 - 70, cy - 16 + off); x.lineTo(cx + dw / 2 + 70, cy - 16 + off); x.stroke();
      x.beginPath(); x.moveTo(cx + off, cy - 16 - dh / 2 - 55); x.lineTo(cx + off, cy - 16 + dh / 2 + 55); x.stroke();
      const px = cx - dw / 2 - 65 + (((t * 140 + Math.abs(i) * 45) % (dw + 130)));
      x.fillStyle = '#FFC66E';
      x.beginPath(); x.arc(px, cy - 16 + off, 5, 0, 7); x.fill();
    }
    x.fillStyle = '#241B4B';
    x.strokeStyle = '#FFC66E';
    x.lineWidth = 5;
    x.beginPath(); x.roundRect(cx - dw / 2, cy - 16 - dh / 2, dw, dh, 18); x.fill(); x.stroke();
    // Core tiles inside die
    for (let r = 0; r < 2; r++) for (let c = 0; c < 2; c++) {
      const tx = cx - 44 + c * 48, ty = cy - 60 + r * 48;
      const glow = 0.45 + 0.4 * Math.sin(t * 4 + r * 2 + c);
      x.fillStyle = `rgba(85,214,204,${glow.toFixed(2)})`;
      x.beginPath(); x.roundRect(tx, ty, 38, 38, 6); x.fill();
    }
  } else if (mode === 'chart') {
    // Smooth glowing area curve rising with kinetic dot
    const pts = [];
    for (let i = 0; i <= 12; i++) {
      const u = i / 12;
      const vx = x0 + 54 + u * (w - 108);
      const val = 0.14 + 0.65 * Math.pow(u, 1.4) + 0.05 * Math.sin(u * 8 + t * 2);
      const vy = y0 + h - 76 - val * (h - 140);
      pts.push([vx, vy]);
    }
    const ag = x.createLinearGradient(0, y0 + 50, 0, y0 + h - 76);
    ag.addColorStop(0, 'rgba(255,198,110,.45)');
    ag.addColorStop(1, 'rgba(255,198,110,0)');
    x.fillStyle = ag;
    x.beginPath();
    x.moveTo(pts[0][0], y0 + h - 76);
    for (const q of pts) x.lineTo(q[0], q[1]);
    x.lineTo(pts[pts.length - 1][0], y0 + h - 76);
    x.closePath();
    x.fill();
    x.strokeStyle = '#FFC66E';
    x.lineWidth = 5;
    x.beginPath();
    pts.forEach((q, i) => i ? x.lineTo(q[0], q[1]) : x.moveTo(q[0], q[1]));
    x.stroke();
    const ki = Math.min(pts.length - 1, Math.max(1, Math.floor((0.35 + 0.6 * prog) * (pts.length - 1))));
    x.fillStyle = '#FF6B5E';
    x.beginPath(); x.arc(pts[ki][0], pts[ki][1], 11, 0, 7); x.fill();
  } else if (mode === 'idea') {
    // Glowing lightbulb filament + concentric breakthrough waves
    const pulse = 0.6 + 0.4 * Math.sin(t * 4.2);
    for (let r = 1; r <= 3; r++) {
      x.strokeStyle = `rgba(255,198,110,${(0.42 - r * 0.1) * pulse})`;
      x.lineWidth = 3;
      x.beginPath(); x.arc(cx, cy - 22, 42 + r * 30 + ((t * 24) % 18), 0, 7); x.stroke();
    }
    x.fillStyle = '#FFC66E';
    x.beginPath(); x.arc(cx, cy - 24, 42, 0, 7); x.fill();
    x.fillStyle = '#FFF2C8';
    x.beginPath(); x.arc(cx - 10, cy - 32, 16, 0, 7); x.fill();
    x.fillStyle = '#382B64';
    x.beginPath(); x.roundRect(cx - 18, cy + 16, 36, 26, 7); x.fill();
  } else if (mode === 'neural') {
    // Animated multi-node synapse graph with firing coral/cyan pulses
    const pts = [[cx - 180, cy - 48], [cx - 180, cy + 16], [cx, cy - 64], [cx, cy + 28], [cx + 180, cy - 18]];
    const edges = [[0, 2], [0, 3], [1, 2], [1, 3], [2, 4], [3, 4]];
    edges.forEach(([a, b], idx) => {
      const pa = pts[a], pb = pts[b];
      x.strokeStyle = 'rgba(85,214,204,.42)';
      x.lineWidth = 3;
      x.beginPath(); x.moveTo(pa[0], pa[1]); x.lineTo(pb[0], pb[1]); x.stroke();
      const u = ((t * 0.9 + idx * 0.19) % 1.0);
      x.fillStyle = idx % 2 ? '#FF6B5E' : '#FFC66E';
      x.beginPath(); x.arc(lerp(pa[0], pb[0], u), lerp(pa[1], pb[1], u), 6, 0, 7); x.fill();
    });
    pts.forEach(([nx, ny], idx) => {
      x.fillStyle = idx === 4 ? '#FF6B5E' : '#55D6CC';
      x.beginPath(); x.arc(nx, ny, 14, 0, 7); x.fill();
      x.fillStyle = '#1D1538';
      x.beginPath(); x.arc(nx, ny, 7, 0, 7); x.fill();
    });
  } else if (mode === 'clock') {
    // Sweeping amber timeline dial
    const r = 68;
    x.strokeStyle = '#FFC66E'; x.lineWidth = 5;
    x.beginPath(); x.arc(cx, cy - 16, r, 0, 7); x.stroke();
    for (let i = 0; i < 12; i++) {
      const a = (i / 12) * Math.PI * 2;
      x.lineWidth = i % 3 === 0 ? 4 : 2;
      x.beginPath(); x.moveTo(cx + Math.sin(a) * (r - 12), cy - 16 - Math.cos(a) * (r - 12)); x.lineTo(cx + Math.sin(a) * (r - 4), cy - 16 - Math.cos(a) * (r - 4)); x.stroke();
    }
    const ma = t * 1.6, ha = t * 0.3 + 0.9;
    x.strokeStyle = '#F8E9CC'; x.lineWidth = 4; x.beginPath(); x.moveTo(cx, cy - 16); x.lineTo(cx + Math.sin(ha) * 34, cy - 16 - Math.cos(ha) * 34); x.stroke();
    x.strokeStyle = '#FF6B5E'; x.lineWidth = 3; x.beginPath(); x.moveTo(cx, cy - 16); x.lineTo(cx + Math.sin(ma) * 52, cy - 16 - Math.cos(ma) * 52); x.stroke();
  } else {
    // Animated multi-stage pipeline nodes with flowing light packets
    const nw = 136, nh = 84;
    const xs = [cx - w * 0.28, cx, cx + w * 0.28];
    x.strokeStyle = 'rgba(85,214,204,.55)';
    x.lineWidth = 4;
    x.beginPath(); x.moveTo(xs[0], cy - 18); x.lineTo(xs[2], cy - 18); x.stroke();
    const pktX = xs[0] + ((t * 160) % Math.max(10, xs[2] - xs[0]));
    x.fillStyle = '#FFC66E';
    x.beginPath(); x.arc(pktX, cy - 18, 8, 0, 7); x.fill();
    for (let i = 0; i < 3; i++) {
      const nx = xs[i], ny = cy - 18;
      const active = Math.abs(pktX - nx) < 60;
      x.fillStyle = active ? '#352668' : '#211842';
      x.strokeStyle = active ? '#FFC66E' : '#55D6CC';
      x.lineWidth = active ? 4.5 : 3;
      x.beginPath(); x.roundRect(nx - nw / 2, ny - nh / 2, nw, nh, 14); x.fill(); x.stroke();
      x.fillStyle = lblCol;
      x.font = '700 20px "Segoe UI",Arial,sans-serif';
      x.textAlign = 'center';
      x.textBaseline = 'middle';
      x.fillText(String(kw[i] || `STAGE ${i + 1}`).slice(0, 10).toUpperCase(), nx, ny);
    }
  }

  // Crisp bottom keyword strip inside glass frame
  x.fillStyle = '#FFC66E';
  x.font = '700 22px "Segoe UI",Arial,sans-serif';
  x.textAlign = 'center';
  x.textBaseline = 'middle';
  x.fillText(kw.slice(0, 3).join('  •  ').slice(0, 38).toUpperCase(), cx, y0 + h - 32);
  x.restore();
}

function drawElevatorWorld(x, t, prog = 0.5) {
  // Dusk brushed-brass elevator lobby for lift/button/door stories
  let g = x.createLinearGradient(0, -1400, 0, 1000);
  g.addColorStop(0, '#2A2044');
  g.addColorStop(1, '#4C3362');
  x.fillStyle = g;
  x.fillRect(-1400, -1600, W + 3800, 3200);
  x.fillStyle = '#33244C';
  x.fillRect(-1400, 760, W + 3800, 1200);
  x.fillStyle = '#257E80';
  x.fillRect(-1400, 520, W + 3800, 240);

  // Elevator frame (x = 580..1340, y = 140..760)
  x.fillStyle = '#221736';
  x.beginPath(); x.roundRect(560, 120, 800, 650, 18); x.fill();
  const gap = Math.round(lerp(8, 120, Math.sin(t * 1.3) * 0.5 + 0.5) * 0.4);
  // Warm interior shaft glow
  const ig = x.createLinearGradient(0, 150, 0, 760);
  ig.addColorStop(0, '#FFE0A6'); ig.addColorStop(1, '#FF9B62');
  x.fillStyle = ig;
  x.fillRect(600, 150, 720, 610);
  // Brushed teal/slate doors
  x.fillStyle = '#395A7A';
  x.fillRect(600, 150, 358 - gap, 610);
  x.fillRect(962 + gap, 150, 358 - gap, 610);
  x.strokeStyle = '#1E1532';
  x.lineWidth = 6;
  x.strokeRect(600, 150, 358 - gap, 610);
  x.strokeRect(962 + gap, 150, 358 - gap, 610);

  // Overhead digital floor display
  x.fillStyle = '#140F28';
  x.beginPath(); x.roundRect(850, 42, 220, 62, 12); x.fill();
  x.fillStyle = '#FFC66E';
  x.font = '700 34px "Segoe UI",Arial,sans-serif';
  x.textAlign = 'center';
  x.fillText(`FLOOR ${1 + Math.floor(prog * 6)}`, 960, 84);

  // Wall call panel with glowing button beside elevator
  x.fillStyle = '#2A2246';
  x.beginPath(); x.roundRect(1420, 350, 140, 220, 14); x.fill();
  x.strokeStyle = '#FFC66E';
  x.lineWidth = 3;
  x.stroke();
  const pulse = 0.5 + 0.5 * Math.sin(t * 7.0);
  for (const [by, col, txt] of [[415, '#FF6B5E', 'CLOSE'], [505, '#55D6CC', 'OPEN']]) {
    x.fillStyle = txt === 'CLOSE' ? `rgba(255,107,94,${0.35 + pulse * 0.6})` : col;
    x.beginPath(); x.arc(1490, by, 26, 0, 7); x.fill();
    x.fillStyle = '#F8E9CC';
    x.font = '700 13px "Segoe UI",Arial,sans-serif';
    x.textAlign = 'center';
    x.fillText(txt, 1490, by + 4);
  }
}

function drawCosmosWorld(x, t) {
  // Deep dusk space observatory skyline
  let g = x.createLinearGradient(0, -1400, 0, 1200);
  g.addColorStop(0, '#0E0B26');
  g.addColorStop(0.55, '#2B1F58');
  g.addColorStop(0.85, '#8A488C');
  g.addColorStop(1, '#FF8F7A');
  x.fillStyle = g;
  x.fillRect(-1400, -1600, W + 3800, 3200);

  // Twinkling stars
  const r = rng(42);
  x.fillStyle = 'rgba(248,233,204,.82)';
  for (let i = 0; i < 120; i++) {
    const sx = -400 + r() * 2700, sy = -400 + r() * 1100;
    const rad = 1.2 + r() * 2.2 * (0.6 + 0.4 * Math.sin(t * 2 + i));
    x.beginPath(); x.arc(sx, sy, rad, 0, 7); x.fill();
  }

  // Glowing sunset planet / ring horizon
  const px = 960, py = 270;
  const pg = x.createRadialGradient(px - 30, py - 30, 20, px, py, 210);
  pg.addColorStop(0, '#FFD9A0');
  pg.addColorStop(0.45, '#FF8F7A');
  pg.addColorStop(1, '#5A3278');
  x.fillStyle = pg;
  x.beginPath(); x.arc(px, py, 148, 0, 7); x.fill();
  x.strokeStyle = 'rgba(85,214,204,.65)';
  x.lineWidth = 6;
  x.beginPath(); x.ellipse(px, py, 255, 52, -0.22, 0, 7); x.stroke();
  const satA = t * 1.4;
  x.fillStyle = '#FFC66E';
  x.beginPath(); x.arc(px + Math.cos(satA) * 245, py + Math.sin(satA) * 50, 11, 0, 7); x.fill();

  // Observatory dark deck floor
  x.fillStyle = '#1B1434';
  x.fillRect(-1400, 760, W + 3800, 1200);
  x.fillStyle = 'rgba(255,198,110,.3)';
  x.fillRect(-1400, 756, W + 3800, 6);
}

function drawAtmo(x, kind, t, acc = '#FFC66E') {
  if (!kind || kind === 'clean') return;
  x.save();
  const r = rng(91);
  if (kind === 'rain') {
    x.strokeStyle = 'rgba(232,228,248,.38)'; x.lineWidth = 1.8;
    for (let i = 0; i < 160; i++) {
      const bx = -300 + r() * 2500, py = ((r() * 1400 + t * (900 + r() * 350)) % 1400) - 200;
      x.beginPath(); x.moveTo(bx - py * .12, py); x.lineTo(bx - py * .12 - 5, py + 34); x.stroke();
    }
  } else if (kind === 'snow') {
    x.fillStyle = 'rgba(240,248,255,.72)';
    for (let i = 0; i < 95; i++) {
      const sx = -200 + r() * 2300 + Math.sin(t * 1.3 + i) * 28, sy = ((r() * 1200 + t * (85 + r() * 60)) % 1200) - 100;
      x.beginPath(); x.arc(sx, sy, 2 + r() * 3.5, 0, 7); x.fill();
    }
  } else if (kind === 'embers') {
    for (let i = 0; i < 65; i++) {
      const ex = -100 + r() * 2100 + Math.sin(t * 2.2 + i) * 26, ey = 920 - ((r() * 900 + t * (120 + r() * 80)) % 950);
      x.fillStyle = i % 2 ? '#FF8F7A' : '#FFC66E';
      x.globalAlpha = 0.45 + 0.4 * Math.sin(t * 4 + i);
      x.beginPath(); x.arc(ex, ey, 2 + r() * 3.5, 0, 7); x.fill();
    }
  } else if (kind === 'stars') {
    x.fillStyle = '#F8E9CC';
    for (let i = 0; i < 90; i++) {
      const sx = -300 + r() * 2500, sy = -200 + r() * 760;
      x.globalAlpha = 0.4 + 0.5 * Math.sin(t * 2.6 + i);
      x.beginPath(); x.arc(sx, sy, 1.5 + r() * 2.2, 0, 7); x.fill();
    }
  } else if (kind === 'circuit') {
    x.strokeStyle = acc; x.globalAlpha = 0.16; x.lineWidth = 2.5;
    for (let i = 0; i < 14; i++) {
      const y = 80 + i * 75;
      x.beginPath(); x.moveTo(-200, y); x.lineTo(420 + (i % 3) * 240, y); x.lineTo(500 + (i % 3) * 240, y + 35); x.lineTo(2200, y + 35); x.stroke();
    }
  } else {
    x.fillStyle = acc;
    for (let i = 0; i < 40; i++) {
      const dx = -100 + ((r() * 2100 + t * 28) % 2200), dy = 100 + r() * 680 + Math.sin(t + i) * 14;
      x.globalAlpha = 0.25 + 0.25 * Math.sin(t * 2 + i);
      x.beginPath(); x.arc(dx, dy, 2 + r() * 2.5, 0, 7); x.fill();
    }
  }
  x.restore();
}

function drawThemedBackdrop(x, themeObj, motif, t, topicLbl = '') {
  const T = Object.assign({
    sky_top: '#16213E', sky_bot: '#E94560', wall_top: '#1A1A2E', wall_bot: '#262B44',
    floor_top: '#111827', accent: '#F59E0B', accent2: '#38BDF8', atmosphere: 'dust'
  }, themeObj || window.FILM_THEME || {});
  const m = String(motif || T.motif || 'city_neon').toLowerCase();

  // Bespoke gradient sky / wall
  let bg = x.createLinearGradient(0, -1200, 0, 820);
  bg.addColorStop(0, T.sky_top);
  bg.addColorStop(0.55, T.wall_top);
  bg.addColorStop(1, T.sky_bot);
  x.fillStyle = bg;
  x.fillRect(-1400, -1600, W + 3800, 2600);

  // World-specific layered architectural / nature silhouettes
  if (m === 'mountains' || m === 'desert') {
    const sunX = 1120, sunY = m === 'desert' ? 420 : 340;
    const sg = x.createRadialGradient(sunX, sunY, 15, sunX, sunY, 260);
    sg.addColorStop(0, T.accent); sg.addColorStop(1, 'rgba(255,200,120,0)');
    x.fillStyle = sg; x.beginPath(); x.arc(sunX, sunY, 240, 0, 7); x.fill();
    x.fillStyle = T.wall_bot;
    x.beginPath(); x.moveTo(-800, 780); x.lineTo(180, 320); x.lineTo(640, 780); x.lineTo(1060, 260); x.lineTo(1620, 780); x.lineTo(2200, 380); x.lineTo(2800, 780); x.closePath(); x.fill();
    x.fillStyle = T.wall_top;
    x.beginPath(); x.moveTo(-400, 780); x.lineTo(420, 440); x.lineTo(960, 780); x.lineTo(1480, 410); x.lineTo(2300, 780); x.closePath(); x.fill();
  } else if (m === 'ocean') {
    for (let k = 0; k < 4; k++) {
      const wg = x.createLinearGradient(0, 140 + k * 140, 0, 780);
      wg.addColorStop(0, T.accent2); wg.addColorStop(1, 'rgba(0,0,0,0)');
      x.save(); x.globalAlpha = 0.08; x.fillStyle = wg;
      x.beginPath(); x.moveTo(420 + k * 280, -300); x.lineTo(640 + k * 280, -300); x.lineTo(920 + k * 280, 820); x.lineTo(220 + k * 280, 820); x.closePath(); x.fill(); x.restore();
    }
    x.strokeStyle = T.accent2; x.lineWidth = 4; x.globalAlpha = 0.35;
    for (let wy = 480; wy <= 680; wy += 60) {
      x.beginPath();
      for (let wx = -400; wx <= 2400; wx += 90) x.lineTo(wx, wy + Math.sin(wx * 0.015 + t * 2 + wy) * 14);
      x.stroke();
    }
    x.globalAlpha = 1;
  } else if (m === 'forest') {
    const r = rng(19);
    for (let i = 0; i < 14; i++) {
      const tx = -240 + i * 195 + r() * 40, tw = 26 + r() * 22;
      x.fillStyle = i % 2 ? T.wall_top : T.wall_bot;
      x.fillRect(tx, -200, tw, 990);
      x.beginPath(); x.arc(tx + tw / 2, 160 + r() * 90, 95 + r() * 45, 0, 7); x.fill();
    }
  } else if (m === 'study' || m === 'boardroom') {
    x.fillStyle = T.wall_bot; x.fillRect(-600, 120, 3200, 660);
    for (const bx of [180, 1480]) {
      x.fillStyle = T.floor_top; x.beginPath(); x.roundRect(bx, 180, 340, 560, 12); x.fill();
      for (let s = 0; s < 4; s++) {
        x.fillStyle = T.wall_top; x.fillRect(bx + 20, 210 + s * 130, 300, 16);
        for (let b = 0; b < 7; b++) { x.fillStyle = (b + s) % 2 ? T.accent : T.accent2; x.fillRect(bx + 28 + b * 40, 210 + s * 130 - 65 - ((b * 13) % 30), 28, 65 + ((b * 13) % 30)); }
      }
    }
  } else if (m === 'stage_spotlight') {
    for (const sx of [560, 1360]) {
      const sg = x.createLinearGradient(sx, 0, 960, 780);
      sg.addColorStop(0, T.accent); sg.addColorStop(1, 'rgba(0,0,0,0)');
      x.save(); x.globalAlpha = 0.22; x.fillStyle = sg;
      x.beginPath(); x.moveTo(sx - 40, -200); x.lineTo(sx + 40, -200); x.lineTo(1320, 790); x.lineTo(600, 790); x.closePath(); x.fill(); x.restore();
    }
  } else if (m === 'factory') {
    for (const [gx, gy, gr] of [[320, 280, 120], [560, 420, 85], [1560, 310, 135]]) {
      x.save(); x.translate(gx, gy); x.rotate(t * (gx > 900 ? -0.45 : 0.6)); x.strokeStyle = T.accent; x.lineWidth = 14;
      x.beginPath(); x.arc(0, 0, gr, 0, 7); x.stroke();
      for (let k = 0; k < 8; k++) { x.rotate(Math.PI / 4); x.fillStyle = T.accent; x.fillRect(-10, -gr - 20, 20, 24); }
      x.restore();
    }
  } else {  // city_neon / skyline
    const r = rng(31); let px = -300;
    while (px < 2400) {
      const bw = 90 + r() * 110, bh = 180 + r() * 320;
      x.fillStyle = T.wall_bot; x.fillRect(px, 780 - bh, bw, bh);
      x.fillStyle = T.accent; x.fillRect(px + 10, 780 - bh + 18, 12, 14);
      x.fillStyle = T.accent2; x.fillRect(px + 38, 780 - bh + 54, 12, 14);
      px += bw + 12;
    }
  }

  // Horizon floor + soft horizon reflection
  let fg = x.createLinearGradient(0, 770, 0, 1600);
  fg.addColorStop(0, T.floor_top);
  fg.addColorStop(1, '#08070E');
  x.fillStyle = fg; x.fillRect(-1400, 770, W + 3800, 1200);
  x.fillStyle = T.accent; x.globalAlpha = 0.25; x.fillRect(-1400, 766, W + 3800, 5); x.globalAlpha = 1;
  drawAtmo(x, T.atmosphere, t, T.accent2);
}

