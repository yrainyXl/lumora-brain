// Lumora Brain app icon concepts. Each function returns a 1024×1024 SVG string.
// mode: "light" (default icon), "dark" (iOS dark appearance), "tinted" (iOS tinted, grayscale).
// iOS applies the rounded-corner mask itself, so the artwork fills the full square.

const ICONS = {
  // A · 微光：一团暖色的光，外面是一段由紫渐变到琥珀色的弧，呼应睡眠计时环。
  lumen(mode = "light") {
    const bg = mode === "light"
      ? `<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4b47d6"/><stop offset="1" stop-color="#8e6cff"/></linearGradient>`
      : `<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#14122b"/><stop offset="1" stop-color="#0b0c12"/></linearGradient>`;
    const arc = mode === "tinted"
      ? `<linearGradient id="arc" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#8a8a8a"/><stop offset="1" stop-color="#f2f2f2"/></linearGradient>`
      : `<linearGradient id="arc" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="${mode === "light" ? "#c9c2ff" : "#7d6cff"}"/><stop offset="1" stop-color="#ffc061"/></linearGradient>`;
    const core = mode === "tinted"
      ? `<radialGradient id="core"><stop offset="0" stop-color="#ffffff"/><stop offset=".45" stop-color="#d9d9d9"/><stop offset="1" stop-color="#d9d9d9" stop-opacity="0"/></radialGradient>`
      : `<radialGradient id="core"><stop offset="0" stop-color="#fffaf0"/><stop offset=".38" stop-color="#ffd27a"/><stop offset=".62" stop-color="#ffb547" stop-opacity=".55"/><stop offset="1" stop-color="#ffb547" stop-opacity="0"/></radialGradient>`;
    const bgRect = mode === "tinted" ? `<rect width="1024" height="1024" fill="#000"/>` : `<rect width="1024" height="1024" fill="url(#bg)"/>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><defs>${bg}${arc}${core}</defs>${bgRect}
      <circle cx="512" cy="512" r="300" fill="none" stroke="${mode === "light" ? "#ffffff" : "#ffffff"}" stroke-opacity="${mode === "light" ? ".14" : ".08"}" stroke-width="44"/>
      <path d="M512 212 A300 300 0 1 1 229 612" fill="none" stroke="url(#arc)" stroke-width="44" stroke-linecap="round"/>
      <circle cx="512" cy="512" r="230" fill="url(#core)"/>
      <circle cx="512" cy="512" r="78" fill="${mode === "tinted" ? "#ffffff" : "#fffdf6"}"/>
    </svg>`;
  },

  // B · L 之光：一笔圆润的字母 L，末端是一个琥珀色的光点，像刚写下的一个念头。
  letter(mode = "light") {
    const bgFill = mode === "light" ? "#f7f5ff" : mode === "dark" ? "#0d0f14" : "#000";
    const stroke = mode === "tinted"
      ? `<linearGradient id="st" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#bdbdbd"/><stop offset="1" stop-color="#ffffff"/></linearGradient>`
      : `<linearGradient id="st" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${mode === "light" ? "#5856d6" : "#7d6cff"}"/><stop offset="1" stop-color="${mode === "light" ? "#8e6cff" : "#a68bff"}"/></linearGradient>`;
    const dot = mode === "tinted" ? "#ffffff" : "#ffb547";
    const glow = mode === "tinted" ? "#ffffff" : "#ffb547";
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><defs>${stroke}
      <radialGradient id="gl"><stop offset="0" stop-color="${glow}" stop-opacity=".55"/><stop offset="1" stop-color="${glow}" stop-opacity="0"/></radialGradient></defs>
      <rect width="1024" height="1024" fill="${bgFill}"/>
      <g transform="translate(-42 0)">
      <circle cx="736" cy="742" r="150" fill="url(#gl)"/>
      <path d="M372 250 V650 Q372 742 464 742 H600" fill="none" stroke="url(#st)" stroke-width="128" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="736" cy="742" r="64" fill="${dot}"/>
      </g>
    </svg>`;
  },

  // C · 思绪星座：几条记录连成一张小网，其中一个节点亮着琥珀色——把过去的话带回今天。
  nodes(mode = "light") {
    const bg = mode === "light"
      ? `<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#23275a"/><stop offset="1" stop-color="#121530"/></linearGradient>`
      : `<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0f1122"/><stop offset="1" stop-color="#07080d"/></linearGradient>`;
    const bgRect = mode === "tinted" ? `<rect width="1024" height="1024" fill="#000"/>` : `<rect width="1024" height="1024" fill="url(#bg)"/>`;
    const line = mode === "tinted" ? "#9a9a9a" : "#8e86e8";
    const node = mode === "tinted" ? "#cfcfcf" : "#c9c2ff";
    const hot = mode === "tinted" ? "#ffffff" : "#ffb547";
    const pts = [[300, 330], [520, 250], [700, 420], [360, 610], [610, 690]];
    const edges = [[0, 1], [1, 2], [0, 3], [3, 4], [2, 4], [1, 3]];
    const ls = edges.map(([a, b]) => `<line x1="${pts[a][0]}" y1="${pts[a][1]}" x2="${pts[b][0]}" y2="${pts[b][1]}" stroke="${line}" stroke-opacity=".55" stroke-width="16" stroke-linecap="round"/>`).join("");
    const ns = pts.map(([x, y], i) => i === 4 ? "" : `<circle cx="${x}" cy="${y}" r="${i === 1 ? 50 : 40}" fill="${node}"/>`).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><defs>${bg}
      <radialGradient id="hg"><stop offset="0" stop-color="${hot}" stop-opacity=".6"/><stop offset="1" stop-color="${hot}" stop-opacity="0"/></radialGradient></defs>${bgRect}
      ${ls}${ns}
      <circle cx="610" cy="690" r="170" fill="url(#hg)"/>
      <circle cx="610" cy="690" r="70" fill="${hot}"/>
    </svg>`;
  },
};

if (typeof module !== "undefined") module.exports = ICONS;
