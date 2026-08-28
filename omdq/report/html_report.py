"""Standalone HTML report: one file, no assets, searchable in a browser."""

from __future__ import annotations

import html
import json
from typing import Iterable, Optional

from ..config import Config
from ..models import Summary
from .json_report import summary_dict
from .markdown_report import STATUS_LABEL

_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>OpenMetadata description check</title>
<style>
:root{color-scheme:light dark;--bg:#fbfbfa;--fg:#1c1b19;--muted:#6b6862;--card:#fff;
--line:#e6e3dd;--red:#b3261e;--amber:#a15c00;--green:#1c6b3c;--accent:#2c5aa0}
@media(prefers-color-scheme:dark){:root{--bg:#16161a;--fg:#e8e6e3;--muted:#9b978f;
--card:#1e1e23;--line:#2e2e35;--red:#f2837b;--amber:#e0a458;--green:#6fce97;--accent:#7aa2e3}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,
"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:24px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 24px;font-size:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.card .n{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}
.card .l{color:var(--muted);font-size:12px;margin-top:2px}
.card.red .n{color:var(--red)}.card.amber .n{color:var(--amber)}.card.green .n{color:var(--green)}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
input,select{background:var(--card);color:var(--fg);border:1px solid var(--line);
border-radius:6px;padding:8px 10px;font:inherit;font-size:14px}
input{flex:1;min-width:220px}
.g{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin-bottom:10px}
.g h3{margin:0 0 2px;font-size:16px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.meta{color:var(--muted);font-size:12.5px;margin-bottom:10px}
.badge{display:inline-block;padding:1px 8px;border-radius:99px;font-size:11.5px;
font-weight:600;margin-right:8px;border:1px solid currentColor}
.b-conflict_semantic,.b-glossary_mismatch{color:var(--red)}
.b-conflict_wording{color:var(--amber)}
.b-missing_all,.b-missing_some{color:var(--amber)}
.b-ok{color:var(--green)}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{text-align:left;padding:6px 8px;border-top:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:12px;border-top:0}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;width:1%}
.ex{color:var(--muted);font-size:12px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.sug{margin-top:10px;font-size:13.5px;color:var(--green)}
.empty{color:var(--muted);font-style:italic}
.none{color:var(--muted);padding:40px 0;text-align:center}
footer{color:var(--muted);font-size:12px;margin-top:32px;border-top:1px solid var(--line);padding-top:12px}
</style></head><body><div class="wrap">
<h1>OpenMetadata description check</h1>
<p class="sub">__SUB__</p>
<div class="cards">__CARDS__</div>
<div class="controls">
<input id="q" placeholder="Filter by column name, description or table…">
<select id="st"><option value="">All statuses</option>__OPTS__</select>
</div>
<div id="list"></div>
<footer>__FOOTER__</footer>
</div>
<script>
const GROUPS=__DATA__, LABELS=__LABELS__;
const esc=s=>String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const num=n=>Number(n).toLocaleString();
function card(g){
  const rows=g.variants.map(v=>`<tr><td>${v.empty?'<span class="empty">(no description)</span>':esc(v.description)}
    <div class="ex">${v.tables.slice(0,3).map(esc).join(" · ")}</div></td><td class="n">${num(v.count)}</td></tr>`).join("");
  const sim=g.min_similarity!=null?` · lowest similarity ${g.min_similarity.toFixed(2)}`:"";
  const scope=g.scope_key?` · scope ${esc(g.scope_key)}`:"";
  return `<div class="g"><h3>${esc(g.column_name)}</h3>
    <div class="meta"><span class="badge b-${g.status}">${esc(LABELS[g.status]||g.status)}</span>
    ${num(g.occurrences)} occurrences · ${g.distinct_descriptions} distinct descriptions${sim}${scope}</div>
    <table><tr><th>Description</th><th class="n">Tables</th></tr>${rows}</table>
    ${g.canonical?`<div class="sug">Suggested (${esc(g.canonical_source)}): <b>${esc(g.canonical)}</b></div>`:""}
    </div>`;
}
function render(){
  const q=document.getElementById("q").value.toLowerCase().trim();
  const st=document.getElementById("st").value;
  let out=[],shown=0;
  for(const g of GROUPS){
    if(st&&g.status!==st)continue;
    if(q){
      const hay=(g.column_name+" "+g.variants.map(v=>v.description+" "+v.tables.join(" ")).join(" ")).toLowerCase();
      if(!hay.includes(q))continue;
    }
    if(shown++>=400){out.push('<div class="none">Showing the first 400 matches. Narrow the filter to see more.</div>');break;}
    out.push(card(g));
  }
  document.getElementById("list").innerHTML=out.length?out.join(""):'<div class="none">Nothing matches.</div>';
}
document.getElementById("q").addEventListener("input",render);
document.getElementById("st").addEventListener("change",render);
render();
</script></body></html>
"""


def write_html(
    path,
    store,
    summary: Summary,
    config: Config,
    statuses: Optional[Iterable[str]] = None,
    limit: Optional[int] = 3000,
) -> None:
    groups = list(store.iter_groups(statuses=statuses, limit=limit))
    total = summary.violations

    cards = [
        _card(f"{summary.columns_scanned:,}", "columns scanned", ""),
        _card(f"{summary.tables_scanned:,}", "tables", ""),
        _card(f"{summary.groups:,}", "distinct column names", ""),
        _card(f"{total:,}", "names with a problem", "red" if total else "green"),
    ]
    for status in ("conflict_semantic", "conflict_wording", "glossary_mismatch", "missing_all", "missing_some"):
        count = summary.by_status.get(status)
        if count:
            tone = "red" if status in ("conflict_semantic", "glossary_mismatch") else "amber"
            cards.append(_card(f"{count:,}", STATUS_LABEL.get(status, status), tone))

    present = [s for s in summary.by_status if s not in ("ok", "ignored")]
    opts = "".join(
        f'<option value="{html.escape(s)}">{html.escape(STATUS_LABEL.get(s, s))}</option>'
        for s in present
    )

    sub = (
        f"{summary.columns_scanned:,} columns across {summary.tables_scanned:,} tables · "
        f"uniqueness scope <b>{html.escape(summary.scope)}</b> · "
        f"finished in {summary.duration_seconds:.1f}s"
    )
    footer = "Generated by omdq · " + html.escape(json.dumps(summary_dict(summary, config)["config"]))
    if len(groups) < total:
        footer = f"Showing the {len(groups):,} most severe of {total:,} findings. " + footer

    doc = (
        _TEMPLATE.replace("__SUB__", sub)
        .replace("__CARDS__", "".join(cards))
        .replace("__OPTS__", opts)
        .replace("__FOOTER__", footer)
        .replace("__LABELS__", json.dumps(STATUS_LABEL, ensure_ascii=False))
        .replace("__DATA__", json.dumps(groups, ensure_ascii=False))
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(doc)


def _card(number: str, label: str, tone: str) -> str:
    cls = f"card {tone}".strip()
    return f'<div class="{cls}"><div class="n">{html.escape(number)}</div><div class="l">{html.escape(label)}</div></div>'
