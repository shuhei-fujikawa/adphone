#requires -Version 7.2
# Render only these local, reviewed Markdown documents. No network calls.
[CmdletBinding()]
param([string]$OutputPath = (Join-Path $PSScriptRoot 'guide.html'))
$ErrorActionPreference = 'Stop'

$chapters = [ordered]@{
    README = '試験結果'
    system = '製品構成'
    prior = '前回までの開発'
    protocol = '実装と互換性'
    methods = '条件と測定方法'
    evaluation = '実機で確かめること'
    reproduce = '再現手順'
}
$nav = [System.Text.StringBuilder]::new()
$body = [System.Text.StringBuilder]::new()
function Format-StudyTable([System.Text.RegularExpressions.Match]$Table) {
    # Keep a single table for print, desktop and screen readers. The same
    # column labels are repeated inside each row on narrow phone screens.
    $columns = [regex]::Matches($Table.Value, '(?s)<th(?: [^>]*)?>(.*?)</th>')
    if ($columns.Count -lt 2) { throw 'Missing column headings' }
    $index = @{ Cell = 0 }
    $ready = [regex]::Replace($Table.Value, '<td(?=[ >])', {
        param($cell)
        $col = $columns[$index.Cell % $columns.Count]
        $text = [regex]::Replace($col.Groups[1].Value, '<[^>]+>', '')
        $label = [Net.WebUtility]::HtmlEncode([Net.WebUtility]::HtmlDecode($text))
        $index.Cell += 1
        return '<td data-label="' + $label + '"'
    })
    if (($index.Cell % $columns.Count) -ne 0) { throw 'Incomplete row' }
    return '<div class="overflow" tabindex="0" role="region" aria-label="項目別の比較">' + $ready + '</div>'
}
$seq = 0
foreach ($key in $chapters.Keys) {
    $seq += 1
    $num = $seq.ToString('00')
    $src = Join-Path $PSScriptRoot ($key + '.md')
    $doc = (ConvertFrom-Markdown -Path $src).Html
    # Each Markdown document has a separate heading namespace.
    $doc = $doc -replace '(<h[1-6] id=")', ('${1}' + $key + '-')
    foreach ($other in $chapters.Keys) {
        $doc = $doc.Replace(('href="' + $other + '.md"'),('href="#' + $other + '"'))
    }
    $doc = [regex]::Replace($doc, '(?s)<table>.*?</table>', {param($table) Format-StudyTable $table})
    $doc = $doc.Replace('<a href="https://','<a rel="noreferrer" href="https://')
    [void]$nav.AppendLine(('<a href="#{0}"><span>{1}</span>{2}</a>' -f $key,$num,$chapters[$key]))
    [void]$body.AppendLine(('<article id="{0}"><div class="label">第{1}章　{2}</div>' -f $key,$num,$chapters[$key]))
    [void]$body.AppendLine($doc)
    [void]$body.AppendLine('<footer><a href="#top">先頭へ ↑</a><a href="results/index.html">試験データを操作する →</a></footer></article>')
}
$template = @'
<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>アドフォン｜製品構成と通信試験の報告</title>
<style>
:root{color-scheme:light;--bg:#f3f6f5;--ink:#102e35;--muted:#48636a;--rule:#d8e2e0;--accent:#006962}
*{box-sizing:border-box}
html{scroll-padding-top:14px}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.85 system-ui,-apple-system,BlinkMacSystemFont,"Yu Gothic UI","Hiragino Kaku Gothic ProN",Meiryo,sans-serif;font-variant-numeric:tabular-nums}
a{color:var(--accent);text-underline-offset:.22em;text-decoration-thickness:1px;overflow-wrap:anywhere}
a:focus-visible,.overflow:focus-visible{outline:3px solid #345990;outline-offset:3px}
header{background:#10373d;color:#f9ffff}
header>div,.layout{max-width:1320px;margin:auto;padding:28px 4vw}
header>div{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:15px}
header strong{font-size:clamp(20px,3vw,28px);letter-spacing:.015em}
header small{display:block;color:#ade0d5;font-size:14px}
header a{color:#10373d;font-size:15px;font-weight:bold;background:#d4f6ed;border-radius:9px;padding:11px 19px;text-decoration:none}
.layout{display:grid;grid-template-columns:minmax(180px,215px) minmax(0,1fr);gap:30px}
nav{display:flex;flex-direction:column;position:sticky;top:16px;height:max-content;padding:6px 0}
nav a{color:var(--ink);font-weight:650;display:flex;align-items:center;border-bottom:1px solid var(--rule);padding:12px 4px;text-decoration:none;gap:12px;font-size:15px}
nav span{color:var(--accent);font-size:12px;font-weight:500}
nav a:hover,nav a:focus{background:#e1efec}
main{min-width:0}
article{min-width:0;border:1px solid var(--rule);border-radius:12px;background:white;padding:clamp(18px,3.6vw,44px);margin-bottom:28px;overflow-wrap:anywhere}
article:target{border-color:#78afa7}
.label{font-weight:700;color:var(--accent);font-size:13px;letter-spacing:.07em}
h1,h2,h3,h4{line-height:1.45}
h1{font-size:clamp(23px,3.2vw,31px);margin:.45em 0 .85em}
h2{font-size:clamp(19px,2.8vw,24px);margin:2.1em 0 .55em;border-top:1px solid var(--rule);padding-top:1em}
h3{font-size:18px;margin:1.6em 0 .5em}
p{margin:.78em 0}li{margin:.55em 0}ul,ol{padding-left:1.5em}
code,pre{font: .91em/1.65 ui-monospace,Consolas,monospace}
code{color:#1b5360;background:#edf5f6;border-radius:4px;padding:.13em .25em}
pre{color:#e7f4f5;background:#153d46;border-radius:9px;padding:16px;overflow:auto}
pre code{padding:0;background:inherit;color:inherit;font-size:1em}
.overflow{max-width:100%;overflow:auto;margin:20px 0;border:1px solid var(--rule);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:14px;line-height:1.68}
thead{background:#e8f3f1}
th,td{padding:13px 15px;text-align:left;vertical-align:top;border-bottom:1px solid var(--rule);min-width:7.8em}
th{color:#164d4a;font-weight:700}tbody tr:last-child td{border-bottom:0}
tbody tr:nth-child(even){background:#f8faf9}tbody tr:hover{background:#f1f8f7}
table td:first-child{font-weight:600}table td[style*="right"]{white-space:nowrap}
footer{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;font-size:14px;margin-top:34px;padding-top:12px;border-top:1px solid var(--rule)}
@media(max-width:880px){.layout{display:block}nav{position:static;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 10px;margin-bottom:18px;padding:0}nav a{font-size:14px;gap:7px}}
@media screen and (max-width:820px){
  .overflow{overflow:visible;border:0}
  table,tbody,tr,td{display:block;width:100%;min-width:0}
  thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  tbody tr{border:1px solid var(--rule);border-radius:9px;margin:0 0 14px;overflow:hidden}
  tbody tr:nth-child(even){background:white}
  td{padding:10px 13px}
  td:first-child{background:#e3f3f0;color:#103f42;font-size:15px}
  td:not(:first-child)::before{content:attr(data-label);display:block;font-weight:650;color:var(--accent);font-size:13px;margin-bottom:3px}
  table td[style*="right"]{display:flow-root;white-space:normal;font-weight:bold}
  table td[style*="right"]::before{float:left;max-width:63%;margin-bottom:0;text-align:left}
}
@media(max-width:540px){body{font-size:15px}.layout{padding:12px 10px}header>div{padding:21px 19px}article{padding:15px}nav{padding:0 6px}nav a{font-size:13px}}
@media print{body{font-size:10pt;color:#000;background:#fff}.layout{display:block;padding:0}header,nav,footer{display:none}article{padding:0;border:0;break-before:page}article:first-child{break-before:auto}.overflow{overflow:visible;border:0}pre{white-space:pre-wrap;color:#111;background:#fff}table{font-size:8pt;table-layout:fixed}td,th{min-width:0;padding:4px}tr{break-inside:avoid}h2,h3{break-after:avoid}}
</style>
</head>
<body id="top">
<header><div><div><strong>アドフォン　通信試験報告</strong><small>製品構成の照合と仮想網の検証　｜　開発PC内の試験</small></div>
<a href="results/index.html">試験データを操作する →</a></div></header>
<div class="layout"><nav aria-label="報告の目次">__NAV__</nav>
<main>__CHAPTERS__</main></div></body></html>
'@
$markup = $template.Replace('__NAV__',$nav.ToString()).Replace('__CHAPTERS__',$body.ToString())
$markup = $markup.Replace([string][char]13,'')
[System.IO.File]::WriteAllText($OutputPath,$markup,[System.Text.UTF8Encoding]::new($false))
