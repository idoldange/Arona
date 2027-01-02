// Game review panel: a mini board + one plain-English card per move. Data: GET /api/chess/review.
const NAMES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" }

const CSS = `
#review { position: fixed; inset: 0; z-index: 58; background: #262421; color: #e8e8e6; overflow-y: auto; touch-action: pan-y;
  display: flex; flex-wrap: wrap; justify-content: center; align-content: flex-start; gap: 14px; padding: 16px 12px calc(72px + var(--rv-safe-bottom)); --rv-safe-bottom: max(env(safe-area-inset-bottom, 0px), var(--discord-safe-area-inset-bottom, 0px)); }
#review[hidden] { display: none; }
#review .rv-board { width: min(92vw, 78vh, 480px); aspect-ratio: 1; position: relative; align-self: start; }
#review .rv-board svg { width: 100%; height: 100%; display: block; }
#review .rv-side { width: min(92vw, 340px); display: flex; flex-direction: column; gap: 10px; }
#review .rv-card { background: #21201e; border-radius: 8px; padding: 12px; white-space: pre-line; }
#review .rv-big { font-size: 17px; font-weight: 700; }
#review .rv-row { display: flex; gap: 8px; }
#review button { flex: 1; min-height: 42px; border: 0; border-radius: 6px; background: #4a4845; color: #fff; font: 700 14px/1.2 inherit; cursor: pointer; }
#review button:disabled { opacity: .4; cursor: default; }
#review .rv-main { background: #779556; }
#review .rv-graph { width: 100%; height: 80px; background: #3d3b38; border-radius: 6px; cursor: pointer; display: block; }
#review .rv-close { position: fixed; left: 50%; transform: translateX(-50%); bottom: calc(10px + var(--rv-safe-bottom)); flex: none; min-width: 160px; min-height: 44px; padding: 0 20px; z-index: 1; background: #b33430; box-shadow: 0 4px 14px rgba(0,0,0,.55); }
`

export function createReview(apiGet, exportPgn) {
    let data = null
    let ply = -1          // -1 = summary / starting position
    let flip = false
    let root = null

    function el(tag, cls, text) {
        const node = document.createElement(tag)
        if (cls) node.className = cls
        if (text !== undefined) node.textContent = text
        return node
    }

    function ensureRoot() {
        if (root) return root
        document.head.appendChild(el("style", "", CSS))
        root = el("div")
        root.id = "review"
        root.hidden = true
        document.body.appendChild(root)
        document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") close() })
        return root
    }

    function xy(square) {       // "e4" -> top-left corner in an 800x800 board
        const file = square.charCodeAt(0) - 97, rank = square.charCodeAt(1) - 49
        return flip ? [(7 - file) * 100, rank * 100] : [file * 100, (7 - rank) * 100]
    }

    function arrow(uci, color) {
        const [ax, ay] = xy(uci.slice(0, 2)), [bx, by] = xy(uci.slice(2, 4))
        const x1 = ax + 50, y1 = ay + 50, x2 = bx + 50, y2 = by + 50
        const a = Math.atan2(y2 - y1, x2 - x1), head = 38
        const cx = x2 - head * Math.cos(a), cy = y2 - head * Math.sin(a)
        const dx = 24 * Math.sin(a), dy = -24 * Math.cos(a)
        return `<g fill="${color}" stroke="${color}" opacity="0.85"><line x1="${x1}" y1="${y1}" x2="${cx}" y2="${cy}" stroke-width="14"/>` +
            `<polygon points="${x2},${y2} ${cx + dx},${cy + dy} ${cx - dx},${cy - dy}" stroke="none"/></g>`
    }

    // A mistake shows the position BEFORE it, with both arrows; other moves show the result.
    function boardSvg() {
        const p = ply >= 0 ? data.plies[ply] : null
        const fen = !p ? data.start_fen : (p.label ? p.fen_before : p.fen)
        let out = `<svg viewBox="0 0 800 800">`
        for (let r = 0; r < 8; r++) for (let c = 0; c < 8; c++) {
            out += `<rect x="${c * 100}" y="${r * 100}" width="100" height="100" fill="${(r + c) % 2 ? "#779556" : "#ebeed0"}"/>`
        }
        fen.split(" ")[0].split("/").forEach((row, rowIndex) => {
            let file = 0
            for (const ch of row) {
                if (/\d/.test(ch)) { file += Number(ch); continue }
                const [x, y] = xy("abcdefgh"[file] + (8 - rowIndex))
                const color = ch === ch.toUpperCase() ? "white" : "black"
                out += `<image href="/chess-pieces/${color}-${NAMES[ch.toLowerCase()]}.png" x="${x + 6}" y="${y + 6}" width="88" height="88"/>`
                file++
            }
        })
        if (p) out += arrow(p.uci, p.label ? "#dc3232" : "#f0c040")
        if (p && p.label && p.best_uci) out += arrow(p.best_uci, "#28aa46")
        return out + `</svg>`
    }

    function graph() {
        const chances = [50, ...data.plies.map((p) => p.white_chance)]
        const step = 600 / Math.max(1, chances.length - 1)
        const pts = chances.map((c, i) => `${i * step},${100 - c}`).join(" ")
        let out = `<polygon points="0,100 ${pts} 600,100" fill="#e8e8e6"/>`
        const colors = { blunder: "#dc3c3c", mistake: "#eb8c28", inaccuracy: "#e6c83c" }
        for (const i of data.mistakes) {
            out += `<line x1="${(i + 1) * step}" y1="0" x2="${(i + 1) * step}" y2="100" stroke="${colors[data.plies[i].label]}" stroke-width="3" vector-effect="non-scaling-stroke"/>`
        }
        out += `<line x1="${(ply + 1) * step}" y1="0" x2="${(ply + 1) * step}" y2="100" stroke="#60a5fa" stroke-width="4" vector-effect="non-scaling-stroke"/>`
        const box = el("div")
        box.innerHTML = `<svg class="rv-graph" viewBox="0 0 600 100" preserveAspectRatio="none">${out}</svg>`
        box.firstChild.addEventListener("click", (ev) => {
            const r = ev.currentTarget.getBoundingClientRect()
            go(Math.round((ev.clientX - r.left) / r.width * data.plies.length) - 1)
        })
        return box.firstChild
    }

    function sideText(color) {
        const s = data.sides[color]
        const who = data.you ? (data.you === color ? " (you)" : " (Arona)") : ""
        return `${color === "white" ? "White" : "Black"}${who}: ${s.accuracy ?? "-"}% good moves score\n` +
            `💀 ${s.blunder} big mistakes\n❌ ${s.mistake} mistakes\n🤔 ${s.inaccuracy} could be better`
    }

    function button(text, onClick, disabled, cls) {
        const b = el("button", cls || "", text)
        b.disabled = Boolean(disabled)
        b.addEventListener("click", onClick)
        return b
    }

    function row(...children) {
        const node = el("div", "rv-row")
        node.append(...children)
        return node
    }

    function go(next) {
        ply = Math.max(-1, Math.min(data.plies.length - 1, next))
        draw()
    }

    function draw() {
        const node = ensureRoot()
        const board = el("div", "rv-board")
        board.innerHTML = boardSvg()
        const side = el("div", "rv-side")
        const p = ply >= 0 ? data.plies[ply] : null
        if (!p) {
            side.append(el("div", "rv-card rv-big", `${data.result}\nArona: ${data.tip}`),
                el("div", "rv-card", sideText("white")), el("div", "rv-card", sideText("black")))
        } else {
            const dots = p.side === "white" ? "." : "..."
            const card = el("div", "rv-card")
            card.append(el("div", "", `Move ${p.number}${dots} ${p.side === "white" ? "White" : "Black"} played ${p.san}`))
            if (p.label) {
                card.append(el("div", "rv-big", `${p.emoji} ${p.word}`), el("div", "rv-big", p.text))
                if (p.best_text) card.append(el("div", "", `🔴 what was played\n🟢 better: ${p.best_text} (${p.best_san})`))
            } else {
                card.append(el("div", "rv-big", "👍 Fine move"))
            }
            side.append(card)
        }
        const nextMistake = data.mistakes.find((i) => i > ply)
        const prevMistake = [...data.mistakes].reverse().find((i) => i < ply)
        side.append(
            graph(),
            row(button("◀ Mistake", () => go(prevMistake), prevMistake === undefined, "rv-main"),
                button("Mistake ▶", () => go(nextMistake), nextMistake === undefined, "rv-main")),
            row(button("‹ Move", () => go(ply - 1), ply < 0), button("📊 Summary", () => go(-1), ply < 0),
                button("Move ›", () => go(ply + 1), ply >= data.plies.length - 1)),
        )
        if (exportPgn) side.append(row(button("📄 Export PGN", () => exportPgn(), false, "rv-main")))
        node.replaceChildren(button("✕ Close", close, false, "rv-close"), board, side)
    }

    function close() { if (root) root.hidden = true }

    async function open() {
        const node = ensureRoot()
        node.hidden = false
        node.replaceChildren(button("✕ Close", close, false, "rv-close"), el("div", "rv-card rv-big", "Checking your game... 🔍"))
        try {
            const result = await apiGet("/api/chess/review", 90000)
            if (node.hidden) return
            data = result
            flip = data.you === "black"
            ply = -1
            draw()
        } catch (e) {
            node.replaceChildren(button("✕ Close", close, false, "rv-close"), el("div", "rv-card rv-big", e.message || "Review failed."))
        }
    }

    return { open, close }
}
