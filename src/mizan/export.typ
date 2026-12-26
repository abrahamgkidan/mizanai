// The layout of an exported PDF (RPT-03). `export.py` hands over the words and figures.
#let d = json(bytes(sys.inputs.data))
#let soft = rgb("#5a6a66")
#let line = 0.4pt + rgb("#cfd8d5")

// A word wider than its column may break anywhere, or it would cover the next column. Needs a context.
#let fitted(s, width) = s.split(" ").map(w => {
  if w.len() > 8 and measure(w).width > width { w.clusters().join(sym.zws) } else { w }
}).join(" ")

#set document(title: "MizanAI: " + d.title, author: "MizanAI")
#set text(font: ("Noto Sans", "Noto Sans Ethiopic"), size: 8pt, fill: rgb("#17211f"), lang: "en")
#set page(
  paper: "a4", flipped: true, margin: (x: 14mm, top: 13mm, bottom: 16mm),
  footer: context text(size: 7.5pt, fill: soft)[
    MizanAI. Confidential. #d.stamp. #h(1fr) Page #counter(page).display() of #counter(page).final().first()
  ],
)
#set table.cell(breakable: false)
#show heading.where(level: 1): set text(size: 18pt)
#show heading.where(level: 2): set text(size: 12pt)
#show heading.where(level: 2): set block(above: 16pt, below: 8pt)

= #d.title
#text(size: 10pt, fill: soft, d.subtitle)

#for n in d.notes [#n \ ]

#for t in d.tables [
  #let widths = t.widths.map(w => w / t.widths.sum() * (297mm - 28mm) - 8pt)
  == #t.name
  #if t.rows.len() == 0 [#t.empty] else {
    context table(
      columns: t.widths.map(w => w * 1fr),
      align: (x, _) => if t.right.at(x) { right } else { left },
      inset: (x: 4pt, y: 3.5pt),
      stroke: (_, _) => (left: none, right: none, top: none, bottom: line),
      fill: (_, y) => if y == 0 { rgb("#eef3f1") },
      table.header(..t.heads.map(h => strong(h))),
      ..t.rows.map(r => r.zip(widths).map(((s, w)) => fitted(s, w))).flatten()
    )
  }
]

== About this file
#for (label, value) in d.about [*#label:* #value \ ]
