import React, { useEffect, useMemo, useRef, useState } from 'react'

const uniqSorted = (arr) => [...new Set(arr)].sort()
// XSS-safe rendering of the Genie answer: HTML-escape the LLM/data text FIRST, then apply
// the minimal **bold** / newline formatting. Never inject un-escaped LLM output into the DOM.
const escHtml = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const fmtAnswer = (s) => escHtml(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n/g, '<br>')
// hover explanations for the Pipeline Quality (AI-vs-ground-truth) metrics
const TIP = {
  'topic_set_exact': 'Share of conversations where the AI\'s exact set of topics matches ground truth. Penalized by taxonomy boundaries (e.g. a WiFi-password question read as Tech vs FAQ).',
  'topic_recall (all topics found)': 'Average fraction of the true topics the AI detected per conversation. The real multi-intent metric — high even when a conversation has several topics.',
  'final_outcome': 'Share where the AI\'s predicted outcome (AI Resolved / Transfer to Human / Drop / Deflection) matches ground truth, inferred from the dialogue text only.',
  'topic_set_acceptable (of exact-match misses)': 'Of the AI\'s exact-set misses, the share an LLM-as-judge ruled an acceptable, defensible topic label → most "errors" are boundary calls.',
  'transfer_reason_grounded': 'Share of the AI-written transfer reasons that an LLM-as-judge found grounded in (supported by) the transcript.',
}
// turn the active filter chips into a natural-language scope for Genie
function filterPhrase(f) {
  const parts = [], add = (set, lbl) => { if (set.size) parts.push(`${lbl} ${[...set].join('/')}`) }
  add(f.channel, 'channel'); add(f.cat, 'category'); add(f.outcome, 'outcome'); add(f.dropstage, 'drop stage'); add(f.reason, 'transfer reason'); add(f.tool, 'tool'); add(f.intent, 'intent')
  return parts.length ? `Considering only ${parts.join(' and ')}, ` : ''
}
const fmt = (n) => (n ?? 0).toLocaleString('en-US')
const CATS = new Set(['Tech', 'Billing', 'Payment', 'Offers', 'Churn', 'Sales', 'FAQ', 'Retention'])
function colorFor(node) {
  if (node === 'IVR' || node === 'WA') return '#0B5394'
  if (node.includes('Transfer to Human')) return '#FF3621'
  if (node.includes('WhatsApp') || node.startsWith('→')) return '#26A69A'
  if (node.startsWith('✖') || node.includes('Drop')) return '#919191'
  if (node.startsWith('✓')) return '#00A972'
  if (node.startsWith('⇒')) return '#FF3621'
  if (CATS.has(node)) return '#FFAB00'
  if (node === node.toLowerCase() || node.includes('_')) return '#8BCAE7'
  return '#AB4057'
}

// ---- aggregate graph for the Journey Flow Sankey ----
// Intermediate nodes are positional (pos|label). The FINAL node of each path (the outcome)
// is MERGED by label into one rightmost column, with a wide gap before it -> no label collisions.
function buildAggregate(convs) {
  const pidx = new Map(), tidx = new Map(), order = [], links = new Map()
  let maxIP = 0
  const nid = (pos, label) => { const k = pos + '|' + label; if (!pidx.has(k)) { pidx.set(k, order.length); order.push({ pos, label, term: false }) } return pidx.get(k) }
  const tid = (label) => { if (!tidx.has(label)) { tidx.set(label, order.length); order.push({ pos: null, label, term: true }) } return tidx.get(label) }
  for (const c of convs) {
    const L = c.seq.length
    for (let p = 0; p < L - 1; p++) {
      const a = nid(p, c.seq[p])
      const b = (p + 1 === L - 1) ? tid(c.seq[p + 1]) : nid(p + 1, c.seq[p + 1])
      const lk = a + '>' + b; links.set(lk, (links.get(lk) || 0) + 1)
      maxIP = Math.max(maxIP, p)
    }
  }
  const source = [], target = [], value = []
  for (const [lk, v] of links) { const [a, b] = lk.split('>').map(Number); source.push(a); target.push(b); value.push(v) }
  const outT = new Array(order.length).fill(0), inT = new Array(order.length).fill(0)
  source.forEach((s, i) => { outT[s] += value[i]; inT[target[i]] += value[i] })
  const total = order.map((_, i) => Math.max(outT[i], inT[i]))
  const perCol = {}; order.forEach(o => { const k = o.term ? 'T' : o.pos; perCol[k] = (perCol[k] || 0) + 1 })
  const maxPerCol = Math.max(...Object.values(perCol), 1)
  return {
    labels: order.map((o, i) => `${o.label} (${total[i]})`),
    colors: order.map(o => colorFor(o.label)),
    x: order.map(o => o.term ? 0.999 : (0.001 + 0.78 * (maxIP ? o.pos / maxIP : 0.5))),  // outcomes pinned right, big gap
    source, target, value, maxPerCol, maxpos: maxIP + 2,
  }
}

// truncate a long node label but keep a trailing " (N)" count; full text shows on hover
function shortLabel(l) {
  const m = l.match(/^(.*?)( \(\d+\))$/)
  const base = m ? m[1] : l, suf = m ? m[2] : ''
  return base.length > 22 ? base.slice(0, 20) + '…' + suf : l
}
function Sankey({ labels, colors, x, source, target, value, height = 460, width }) {
  const ref = useRef(null)
  useEffect(() => {
    if (!window.Plotly || !ref.current) return
    const layout = { margin: { l: 10, r: width ? 120 : 10, t: 8, b: 8 }, font: { size: 12 }, height }
    if (width) layout.width = width
    window.Plotly.react(ref.current, [{
      type: 'sankey', orientation: 'h', arrangement: 'snap',
      node: { label: labels.map(shortLabel), customdata: labels, color: colors || labels.map(colorFor),
              pad: 16, thickness: 20, x, line: { color: '#fff', width: 1 },
              hovertemplate: '%{customdata}<br>%{value} interactions<extra></extra>' },
      link: { source, target, value, color: 'rgba(150,160,170,.32)',
              hovertemplate: '%{source.label} → %{target.label}<br>%{value} interactions<extra></extra>' },
    }], layout, { displayModeBar: false, responsive: !width })
  }, [labels, colors, x, source, target, value, height, width])
  return <div ref={ref} style={{ height }} />
}

function Trends({ trends }) {
  const ref = useRef(null)
  useEffect(() => {
    if (!window.Plotly || !ref.current || !trends.length) return
    const x = trends.map(t => t.day)
    const line = (y, name, color, dash) => ({ x, y, name, mode: 'lines', line: { color, width: 2, dash }, type: 'scatter' })
    window.Plotly.react(ref.current, [
      line(trends.map(t => t.total), 'Total', '#555', 'dot'),
      line(trends.map(t => t.transfer), 'Transfer', '#E0A93B'),
      line(trends.map(t => t.ai), 'AI Resolved', '#3C9A5F'),
      line(trends.map(t => t.drop), 'Drop', '#E0594F'),
      line(trends.map(t => t.deflection), 'Deflection', '#4C8FD6'),
    ], { margin: { l: 40, r: 10, t: 10, b: 30 }, font: { size: 11 }, legend: { orientation: 'h', y: -0.18 },
         hovermode: 'x unified' }, { displayModeBar: false, responsive: true })
  }, [trends])
  return <div ref={ref} style={{ height: 260 }} />
}

// polished LEFT-TO-RIGHT flow for a single conversation: symbols per step, grouped by topic
const STEP_ICON = {
  signal_intent: '🏷️', account_selection: '🔐', network_scan: '📡', device_scan: '📱',
  billing_lookup: '🧾', payment_process: '💳', get_faq_answer: '📚', fallback: '⚠️',
}
function HFlow({ channel, segments }) {
  const outcomeNode = (s) => {
    if (s.outcome === 'AI Resolved') return { icon: '✅', label: 'AI Resolved', cls: 'ok' }
    if (s.outcome === 'Transfer to Human') return { icon: '🙋', label: s.subtype, cls: 'transfer' }
    if (s.outcome === 'Drop') return { icon: '🛑', label: s.subtype, cls: 'drop' }
    if (s.outcome === 'Deflection') return { icon: '💬', label: 'WhatsApp', cls: 'deflect' }
    return { icon: '•', label: s.outcome, cls: 'ok' }
  }
  let t = 0
  const tick = () => { const v = `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; t += 6; return v }
  return (
    <div className="hflow">
      <div className="hf-node chan"><div className="hf-ic">📞</div><div className="hf-lab">{channel}</div><div className="hf-t">start</div></div>
      {segments.map((s, i) => {
        const o = outcomeNode(s)
        const steps = ['signal_intent', ...(s.auth ? ['account_selection'] : []), ...s.tools]
        return (
          <React.Fragment key={i}>
            <div className="hf-arrow">▸</div>
            <div className={'hf-topic ' + o.cls}>
              <div className="hf-thead"><span className="hf-tnum">{i + 1}</span> {s.intent} <span className="hf-tcat">{s.cat}</span></div>
              <div className="hf-row">
                <div className="hf-node intent"><div className="hf-ic">🎯</div><div className="hf-lab">intent</div><div className="hf-t">{tick()}</div></div>
                {steps.map((st, j) => (
                  <React.Fragment key={j}><span className="hf-mini">→</span>
                    <div className="hf-node step"><div className="hf-ic">{STEP_ICON[st] || '🔧'}</div><div className="hf-lab">{st}</div><div className="hf-t">{tick()}</div></div>
                  </React.Fragment>
                ))}
                <span className="hf-mini">→</span>
                <div className={'hf-node out ' + o.cls}><div className="hf-ic">{o.icon}</div><div className="hf-lab">{o.label}</div><div className="hf-t">{tick()}</div></div>
              </div>
            </div>
          </React.Fragment>
        )
      })}
    </div>
  )
}

// per-topic timeline (vertical) — kept as an alternate
function Timeline({ channel, segments }) {
  const outcomeOf = (s) => {
    if (s.outcome === 'AI Resolved') return { txt: '✓ AI Resolved', cls: 'ok' }
    if (s.outcome === 'Transfer to Human') return { txt: `⇒ Transfer: ${s.subtype}`, cls: 'transfer' }
    if (s.outcome === 'Drop') return { txt: `✖ ${s.subtype}`, cls: 'drop' }
    if (s.outcome === 'Deflection') return { txt: '→ WhatsApp', cls: 'deflect' }
    return { txt: s.outcome || '—', cls: 'ok' }
  }
  return (
    <div className="timeline">
      <div className="tl-start"><span className="tl-chan">{channel}</span> session start</div>
      {segments.map((s, i) => {
        const o = outcomeOf(s)
        return (
          <div className="tl-topic" key={i}>
            <div className="tl-line" />
            <div className="tl-num">{i + 1}</div>
            <div className="tl-body">
              <div className="tl-head"><b>{s.intent}</b><span className="tl-cat">{s.cat}</span>
                <span className={'tl-out ' + o.cls}>{o.txt}</span></div>
              <div className="tl-steps">
                <span className="step sig">signal_intent</span>
                {s.tools.map((t, j) => <span key={j} className="step">{t}</span>)}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}

// % flow summary that reacts to the same filters as the Sankey — focus on transfer & drops
const OC_COLOR = { 'AI Resolved': '#00A972', 'Transfer to Human': '#FF3621', 'Drop': '#919191', 'Deflection': '#26A69A' }
const CAT_PALETTE = { Tech: '#FF6A3D', Billing: '#FFAB00', Payment: '#FF8A00', Offers: '#8E7CC3', FAQ: '#00A972', Sales: '#8BCAE7', Churn: '#E91E8C', Retention: '#AB4057' }
function Bar({ label, pct, n, color }) {
  return (
    <div className="fb"><div className="fb-l">{label}</div>
      <div className="fb-track"><div className="fb-fill" style={{ width: Math.max(pct, 1) + '%', background: color }} /></div>
      <div className="fb-v">{pct}%<small>{n != null ? ` (${n})` : ''}</small></div></div>
  )
}
function FlowSummary({ convs }) {
  const n = convs.length || 1
  const pc = (k) => Math.round(1000 * k / n) / 10
  const count = (f) => convs.filter(f).length
  const outcomes = ['AI Resolved', 'Transfer to Human', 'Drop', 'Deflection']
  const oc = Object.fromEntries(outcomes.map(o => [o, count(c => c.outcome === o)]))
  const authed = count(c => c.segments.some(s => s.auth)), diag = count(c => c.segments.some(s => s.tools && s.tools.length))
  const drops = convs.filter(c => c.outcome === 'Drop'); const dn = drops.length || 1
  const dstage = ['Drop Up', 'Drop Mid', 'Drop Down'].map(s => [s, drops.filter(c => c.subtype === s).length])
  const xfers = convs.filter(c => c.outcome === 'Transfer to Human'); const xn = xfers.length || 1
  const xcat = {}; xfers.forEach(c => { const s = c.segments.find(s => s.outcome === 'Transfer to Human') || c.segments[c.segments.length - 1]; const k = s ? s.cat : '?'; xcat[k] = (xcat[k] || 0) + 1 })
  const byCat = {}; convs.forEach(c => c.segments.forEach(s => { (byCat[s.cat] = byCat[s.cat] || {})[s.outcome] = (byCat[s.cat][s.outcome] || 0) + 1 }))
  return (
    <div className="fs-grid">
      <div className="fs-card"><h4>Conversion funnel</h4>
        <Bar label="Sessions" pct={100} n={n} color="#0B5394" />
        <Bar label="Identified account" pct={pc(authed)} n={authed} color="#1769aa" />
        <Bar label="Ran diagnostics" pct={pc(diag)} n={diag} color="#3a86c8" />
        {outcomes.map(o => <Bar key={o} label={o} pct={pc(oc[o])} n={oc[o]} color={OC_COLOR[o]} />)}
      </div>
      <div className="fs-card"><h4>🛑 Drops — where they leave (of {drops.length})</h4>
        {dstage.map(([s, k]) => <Bar key={s} label={s} pct={Math.round(1000 * k / dn) / 10} n={k} color="#919191" />)}
      </div>
      <div className="fs-card"><h4>🙋 Transfers to a human agent — by topic (of {xfers.length})</h4>
        {Object.entries(xcat).sort((a, b) => b[1] - a[1]).map(([c, k]) => <Bar key={c} label={c} pct={Math.round(1000 * k / xn) / 10} n={k} color={CAT_PALETTE[c] || '#FF3621'} />)}
      </div>
      <div className="fs-card wide"><h4>Outcome mix by topic (segment grain)</h4>
        {Object.entries(byCat).sort((a, b) => Object.values(b[1]).reduce((x, y) => x + y, 0) - Object.values(a[1]).reduce((x, y) => x + y, 0)).map(([cat, m]) => {
          const tot = Object.values(m).reduce((x, y) => x + y, 0) || 1
          return (
            <div className="fs-stack" key={cat}>
              <div className="fs-stack-l">{cat}<small>{tot}</small></div>
              <div className="fs-stack-bar">
                {outcomes.filter(o => m[o]).map(o => <div key={o} style={{ width: 100 * m[o] / tot + '%', background: OC_COLOR[o] }} title={`${o}: ${Math.round(100 * m[o] / tot)}%`} />)}
              </div>
            </div>
          )
        })}
        <div className="fs-legend">{outcomes.map(o => <span key={o}><i style={{ background: OC_COLOR[o] }} />{o}</span>)}</div>
      </div>
    </div>
  )
}

const Sec = ({ icon, title, sub, badge, children }) => (
  <section className="sec">
    <div className="sechead"><span className="ic">{icon}</span><h2>{title}</h2>
      {badge && <span className="badge">{badge}</span>}</div>
    {sub && <p className="subtle">{sub}</p>}
    {children}
  </section>
)

function SessionOutcomes({ s }) {
  const maxIntent = Math.max(...s.topIntents.map(i => i.total), 1)
  const cell = (n, t, color) => n ? <span style={{ color }}>{fmt(n)} <small>({(100 * n / t).toFixed(1)}%)</small></span>
    : <span className="zero">0</span>
  return (
    <>
      <div className="hero">
        <span className="phone">📞</span>
        <span className="hnum">{fmt(s.totalSessions)}</span>
        <span className="hlab"><b>Total Sessions</b><br />100%</span>
      </div>

      {s.enrichment && (
        <Sec icon="🤖" title="Pipeline Quality — AI Functions vs Ground Truth"
             sub="ai_query inferred topics/outcome from the raw dialogue ONLY; scored vs planted ground truth, then an LLM-as-judge adjudicates boundary cases.">
          <div className="cards">
            {s.enrichment.map(m => (
              <div key={m.label} className="kcard tipped" data-tip={TIP[m.label] || ''} style={{ borderLeftColor: m.kind === 'judge' ? '#6b3fa0' : '#00A972' }}>
                <div className="kc-n">{m.score}%</div><div className="kc-l">{m.label} <span className="tip-i">ⓘ</span></div>
                <div className="kc-p">n={m.n} · {m.kind === 'judge' ? 'LLM-judge' : 'vs GT'}</div>
              </div>
            ))}
          </div>
        </Sec>
      )}

      <Sec icon="🎯" title="Call Drivers" sub="Classified by AVA intent detection.">
        <div className="cards">
          {s.callDrivers.map(c => (
            <div key={c.label} className="kcard" style={{ borderLeftColor: c.color }}>
              <div className="kc-n">{fmt(c.count)}</div><div className="kc-l">{c.label}</div>
              <div className="kc-p">{c.pct}%</div>
            </div>
          ))}
        </div>
      </Sec>

      <Sec icon="📊" title="Session Outcome Funnel" sub="How every conversation ends — derived from text analytics on the full transcript.">
        <div className="funnel">
          {s.funnel.map(f => (
            <div key={f.label} className="frow">
              <div className="flabel"><b>{f.label}</b><small>{f.sub}</small></div>
              <div className="ftrack"><div className="fbar" style={{ width: Math.max(f.pct, 6) + '%', background: f.color }}>
                {fmt(f.count)} ({f.pct}%)</div></div>
              <div className="fright">→ {f.pct}%<br /><small>of all</small></div>
            </div>
          ))}
        </div>
      </Sec>

      <Sec icon="⚠️" title="Drop Outcome Breakdown" badge="ABANDONMENT ANALYSIS"
           sub={`Breakdown of ${fmt(s.totalDrops)} sessions where users abandoned the conversation, classified by stage of abandonment.`}>
        <div className="dropwrap">
          <div className="dropcards">
            {s.dropBreakdown.map((d, i) => (
              <div key={d.label} className="dcard">
                <span className="dnum">{i + 1}</span>
                <div><div className="dtitle">{d.label}</div><div className="ddesc">{d.desc}</div></div>
                <div className="dright">{fmt(d.count)}<small>({d.pct}%)</small></div>
              </div>
            ))}
          </div>
          <div className="dropbars">
            {s.dropBreakdown.map(d => (
              <div key={d.label} className="dbarrow">
                <div className="dbtop"><span>{d.label}</span><span>{fmt(d.count)} ({d.pct}%)</span></div>
                <div className="dbtrack"><div className="dbfill" style={{ width: d.pct + '%' }}>{d.pct}%</div></div>
              </div>
            ))}
            <div className="dtotal"><div>Total Drops</div><b>{fmt(s.totalDrops)}</b>
              <small>Drop Mid is the largest share at {s.dropBreakdown[1]?.pct}%</small></div>
          </div>
        </div>
      </Sec>

      <Sec icon="📈" title="Session Trends" sub="Daily session volume by outcome type.">
        <Trends trends={s.trends} />
      </Sec>

      <Sec icon="🧩" title="Top Intents" sub="Most frequent customer intents and their outcome distribution.">
        <div className="tablewrap">
          <table className="intents">
            <thead><tr><th>#</th><th>Intent</th><th>Total</th><th>AI Resolved</th><th>Human</th>
              <th>WhatsApp</th><th>Drop Up</th><th>Drop Mid</th><th>Drop Down</th></tr></thead>
            <tbody>
              {s.topIntents.map((it, i) => (
                <tr key={it.intent}>
                  <td>{i + 1}</td>
                  <td><div className="iname">{it.intent}</div><div className="ikey">{it.key}</div>
                    <div className="ibar"><div style={{ width: 100 * it.total / maxIntent + '%' }} /></div></td>
                  <td><b>{fmt(it.total)}</b></td>
                  <td>{cell(it.ai, it.total, '#2e8b57')}</td>
                  <td>{cell(it.human, it.total, '#d98324')}</td>
                  <td>{cell(it.whatsapp, it.total, '#26A69A')}</td>
                  <td>{cell(it.drop_up, it.total, '#c0392b')}</td>
                  <td>{cell(it.drop_mid, it.total, '#c0392b')}</td>
                  <td>{cell(it.drop_down, it.total, '#c0392b')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Sec>
    </>
  )
}

function ChipGroup({ title, options, selected, onToggle }) {
  return (
    <div className="fgroup"><div className="ftitle">{title}</div>
      <div className="chips">{options.map(o => (
        <button key={o} className={'chip' + (selected.has(o) ? ' on' : '')} onClick={() => onToggle(o)}>{o}</button>
      ))}</div></div>
  )
}

export default function App() {
  const [data, setData] = useState(null)
  const [tab, setTab] = useState('outcomes')
  const [sel, setSel] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [q, setQ] = useState('')
  const [f, setF] = useState({ channel: new Set(), cat: new Set(), intent: new Set(), tool: new Set(), outcome: new Set(), reason: new Set(), dropstage: new Set() })
  const [gOpen, setGOpen] = useState(false)
  const [gQ, setGQ] = useState('')
  const [gRes, setGRes] = useState(null)
  const [gLoad, setGLoad] = useState(false)
  const [gConv, setGConv] = useState(null)
  useEffect(() => { fetch('data.json?t=' + Date.now()).then(r => r.json()).then(setData) }, [])

  const askGenie = async (question) => {
    setGOpen(true); setGQ(question); setGLoad(true); setGRes(null)
    try {
      const r = await fetch('/api/genie/ask', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, conversation_id: gConv })
      })
      const j = await r.json(); setGRes(j); if (j.conversation_id) setGConv(j.conversation_id)
    } catch (e) { setGRes({ answer: '', error: String(e) }) }
    setGLoad(false)
  }

  const opts = useMemo(() => {
    if (!data) return {}
    const c = data.conversations
    return {
      channel: uniqSorted(c.map(x => x.channel)), cat: uniqSorted(c.flatMap(x => x.cats)),
      intent: uniqSorted(c.flatMap(x => x.intents)), tool: uniqSorted(c.flatMap(x => x.tools)),
      outcome: uniqSorted(c.map(x => x.outcome)),
      reason: uniqSorted(c.filter(x => x.outcome === 'Transfer to Human').map(x => x.subtype)),
      dropstage: uniqSorted(c.filter(x => x.outcome === 'Drop').map(x => x.subtype)),
    }
  }, [data])
  const toggle = (g, v) => setF(p => { const n = { ...p, [g]: new Set(p[g]) }; n[g].has(v) ? n[g].delete(v) : n[g].add(v); return n })
  const clearAll = () => setF({ channel: new Set(), cat: new Set(), intent: new Set(), tool: new Set(), outcome: new Set(), reason: new Set(), dropstage: new Set() })
  const filtered = useMemo(() => {
    if (!data) return []
    const hit = (set, vals) => set.size === 0 || vals.some(v => set.has(v))
    return data.conversations.filter(c => hit(f.channel, [c.channel]) && hit(f.cat, c.cats) && hit(f.intent, c.intents) &&
      hit(f.tool, c.tools) && hit(f.outcome, [c.outcome]) && hit(f.reason, [c.subtype]) && hit(f.dropstage, [c.subtype]))
  }, [data, f])
  useEffect(() => { setSel(0) }, [filtered.length])

  if (!data) return <div className="loading">Loading…</div>
  const activeCount = Object.values(f).reduce((n, s) => n + s.size, 0)
  const agg = (tab !== 'outcomes') ? buildAggregate(filtered) : null
  const matches = q ? filtered.filter(c => c.id.toLowerCase().includes(q.toLowerCase())) : filtered
  const cur = matches[sel] || matches[0]

  const Filters = () => (
    <div className="filters">
      <ChipGroup title="Channel" options={opts.channel} selected={f.channel} onToggle={v => toggle('channel', v)} />
      <ChipGroup title="Category" options={opts.cat} selected={f.cat} onToggle={v => toggle('cat', v)} />
      <ChipGroup title="Outcome" options={opts.outcome} selected={f.outcome} onToggle={v => toggle('outcome', v)} />
      <ChipGroup title="Drop stage" options={opts.dropstage} selected={f.dropstage} onToggle={v => toggle('dropstage', v)} />
      <ChipGroup title="Transfer reason" options={opts.reason} selected={f.reason} onToggle={v => toggle('reason', v)} />
      <ChipGroup title="Tool" options={opts.tool} selected={f.tool} onToggle={v => toggle('tool', v)} />
      <ChipGroup title="Intent" options={opts.intent} selected={f.intent} onToggle={v => toggle('intent', v)} />
      <div className="fbar"><span>{filtered.length} / {data.conversations.length} sample conversations{activeCount ? ` · ${activeCount} filters` : ''}</span>
        {activeCount > 0 && <button className="clear" onClick={clearAll}>Clear filters</button>}</div>
    </div>
  )

  return (
    <div className="app">
      <header><h1>Contact Center — Interaction Intelligence <span className="tag">demo</span></h1>
        <p>Synthetic telco contact-center analytics · {fmt(data.summary.totalSessions)} sessions · sample of {data.sampleSize} for drill-down.</p></header>

      <div className="tabs">
        <button className={tab === 'outcomes' ? 'on' : ''} onClick={() => setTab('outcomes')}>Session Outcomes</button>
        <button className={tab === 'journey' ? 'on' : ''} onClick={() => setTab('journey')}>Journey Flow</button>
        <button className={tab === 'explorer' ? 'on' : ''} onClick={() => setTab('explorer')}>Conversation Explorer</button>
      </div>

      {tab === 'outcomes' && <div className="page"><SessionOutcomes s={data.summary} /></div>}

      {tab !== 'outcomes' && (
        <div className="page">
          <div className="legend">{data.legend.map(l => (<span key={l.kind} className="lg"><i style={{ background: l.color }} /> {l.kind}</span>))}</div>
          <Filters />
          {tab === 'journey' && filtered.length > 0 && (
            <Sec icon="📊" title="Flow Summary (%) — Channel → Topic(s) → Steps → Outcome"
                 sub="Reacts to the filters above. Focus: where customers transfer to a human or drop.">
              <button className="explain-btn" onClick={() => askGenie(filterPhrase(f) + 'why do customers transfer to a human or drop in this view? Give the single key insight, grouped by cause, and quantify it.')}>
                🧞 Explain this view with Genie</button>
              <FlowSummary convs={filtered} />
            </Sec>
          )}
          {tab === 'journey' && (
            <Sec icon="🔀" title="Multi-Intent Journey" sub="Channel → Topic(s) → Steps → Outcome. Node labels show interaction counts. Width = volume. Scroll vertically; use filters to reduce clutter.">
              {filtered.length ? (() => {
                const baseW = Math.max(1100, (agg.maxpos + 1) * 250 + 120)  // wider columns + truncated labels avoid collisions
                const baseH = Math.min(3200, Math.max(560, agg.maxPerCol * 26))
                return (<>
                  <div className="zoombar">
                    <span>Zoom</span>
                    <input type="range" min="0.6" max="3" step="0.1" value={zoom} onChange={e => setZoom(+e.target.value)} />
                    <span className="zval">{Math.round(zoom * 100)}%</span>
                    <button className="zreset" onClick={() => setZoom(1)}>Reset</button>
                    <span className="zhint">drag to pan · scrollbars to move</span>
                  </div>
                  <div className="zoom-outer">
                    <div style={{ width: baseW * zoom, height: baseH * zoom }}>
                      <div style={{ transform: `scale(${zoom})`, transformOrigin: '0 0', width: baseW, height: baseH }}>
                        <Sankey labels={agg.labels} colors={agg.colors} x={agg.x} source={agg.source} target={agg.target} value={agg.value}
                          width={baseW} height={baseH} />
                      </div>
                    </div>
                  </div>
                </>)
              })() : <div className="empty">No conversations match the filters.</div>}
            </Sec>
          )}
          {tab === 'explorer' && (
            <Sec icon="🔎" title="Conversation Explorer" sub="Search or paste a conversation ID to see its journey + raw transcript.">
              {filtered.length ? (<>
                <input className="idsearch" type="text" value={q} placeholder="🔎 Search or paste a conversation ID…"
                  onChange={e => { setQ(e.target.value); setSel(0) }} />
                {matches.length === 0
                  ? <div className="empty">No ID matches “{q}”.</div>
                  : <select value={sel} onChange={e => setSel(+e.target.value)}>
                      {matches.slice(0, 300).map((c, i) => <option key={c.id} value={i}>{c.id}  ·  {c.outcome}{c.numSegments > 1 ? `  ·  ${c.numSegments} topics` : ''}</option>)}
                    </select>}
                {cur && (<>
                <div className="meta"><div><b>ID</b> {cur.id}</div><div><b>Started</b> {cur.started}</div>
                  <div><b>Channel</b> {cur.channel}</div><div><b>Topics</b> {cur.topics}</div>
                  <div><b>Outcome</b> {cur.outcome}{cur.subtype ? ' · ' + cur.subtype : ''}</div></div>
                {cur.ai && (
                  <div className="aicard">
                    <div className="ai-h">🤖 AI Functions inference (from raw dialogue) vs ground truth</div>
                    {cur.ai.summary && <div className="ai-sum">“{cur.ai.summary}”</div>}
                    <div className="ai-row"><span className="ai-k">Topics</span>
                      <b>AI:</b> {cur.ai.ai_topics.join(', ') || '—'}
                      <span className={'mtag ' + (cur.ai.topics_match ? 'mok' : 'mno')}>{cur.ai.topics_match ? 'exact match' : `recall ${Math.round(cur.ai.topic_recall * 100)}%`}</span>
                      <b className="gtb">GT:</b> {cur.ai.gt_topics.join(', ')}</div>
                    <div className="ai-row"><span className="ai-k">Outcome</span>
                      <b>AI:</b> {cur.ai.ai_outcome}
                      <span className={'mtag ' + (cur.ai.outcome_match ? 'mok' : 'mno')}>{cur.ai.outcome_match ? '✓' : '✗'}</span>
                      <b className="gtb">GT:</b> {cur.ai.gt_outcome}</div>
                    {cur.ai.ai_reason && <div className="ai-row"><span className="ai-k">Transfer reason (AI)</span> {cur.ai.ai_reason}</div>}
                    <div className="ai-row"><span className="ai-k">Sentiment</span> {cur.ai.sentiment}</div>
                  </div>
                )}
                <h3>Summary by topic</h3>
                <Timeline channel={cur.channel} segments={cur.segments} />
                <h3>Journey flow</h3>
                <div className="hflow-scroll"><HFlow channel={cur.channel} segments={cur.segments} /></div>
                <h3>Raw transcript (with timestamps)</h3>
                <div className="transcript">
                  {(() => { let t = 0
                    return cur.transcript.split(/(?=AVA: |Customer: |TOOL: |RESULT \(SUCCESS\) )/).map((ln, i) => {
                      ln = ln.trim(); if (!ln) return null
                      const time = `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; t += 6
                      const cls = ln.startsWith('Customer:') ? 'cust' : ln.startsWith('TOOL:') ? 'tool'
                        : ln.startsWith('RESULT') ? 'result' : 'ava'
                      return <div className="tr-line" key={i}><span className="tr-t">{time}</span><span className={'tr-b ' + cls}>{ln}</span></div>
                    })
                  })()}
                </div>
                </>)}
              </>) : <div className="empty">No conversations match the filters.</div>}
            </Sec>
          )}
        </div>
      )}

      <button className="genie-fab" onClick={() => setGOpen(o => !o)}>🧞 Ask Genie</button>
      {gOpen && (
        <div className="genie-panel">
          <div className="gp-head"><span>🧞 Genie</span><button onClick={() => setGOpen(false)}>×</button></div>
          <div className="gp-ask">
            <input value={gQ} onChange={e => setGQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && gQ.trim() && askGenie(gQ)}
              placeholder="Ask about transfers, drops, AI accuracy…" />
            <button onClick={() => gQ.trim() && askGenie(gQ)} disabled={gLoad}>Ask</button>
          </div>
          <div className="gp-suggest">
            {['Why do customers transfer to a human?',
              'What steps did the bot take before transferring to a human?',
              'Did the bot attempt self-service before transferring, or go straight to an agent?',
              'Which topics most often lead to a transfer to a human?',
              'How accurate is the AI inference compared to ground truth?',
              'Break down outcomes overall'].map(s => (
              <button key={s} className="gp-chip" onClick={() => askGenie(s)} disabled={gLoad}>{s}</button>
            ))}
          </div>
          <div className="gp-body">
            {gLoad && <div className="gp-load">Genie is thinking…</div>}
            {gRes && gRes.error && <div className="gp-err">{gRes.error}</div>}
            {gRes && gRes.answer && <div className="gp-answer" dangerouslySetInnerHTML={{ __html: fmtAnswer(gRes.answer) }} />}
            {gRes && gRes.rows && gRes.rows.length > 0 && (
              <table className="gp-table"><thead><tr>{Object.keys(gRes.rows[0]).map(k => <th key={k}>{k}</th>)}</tr></thead>
                <tbody>{gRes.rows.slice(0, 12).map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j}>{String(v)}</td>)}</tr>)}</tbody></table>
            )}
            {gRes && gRes.sql && <details className="gp-sql"><summary>SQL generated by Genie</summary><pre>{gRes.sql}</pre></details>}
          </div>
        </div>
      )}
    </div>
  )
}
