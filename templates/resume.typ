// One-page, single-column, ATS-safe resume. Data: resume.json (written by agents/tailor.py
// or agents/master.py). Text only: no tables, columns, icons or images, so parsers read it
// top to bottom exactly as a person does. Section order is fixed and mirrored in
// resume.json "sections" so checks/ats_parse.py can verify reading order.
#let d = json("resume.json")
#let accent = rgb("#1F3864")
#let muted = rgb("#404040")
#let layout = d.at("layout", default: (:))
#let pubs-in-projects = layout.at("publications_in_projects", default: false)
#let pubs-after-projects = layout.at("publications_after_projects", default: false) and not pubs-in-projects

#set document(title: d.person.name + " - Resume", author: d.person.name)
#set page(paper: "us-letter", margin: (x: 0.55in, top: 0.45in, bottom: 0.4in))
#set text(font: ("Lato", "DejaVu Sans"), size: 11pt, lang: "en", ligatures: false)
#set par(justify: false, leading: 0.48em, spacing: 0.5em)
#set list(indent: 0.35em, body-indent: 0.45em, spacing: 0.36em, marker: [•])

#show heading.where(level: 1): it => block(above: 0.8em, below: 0.42em, width: 100%)[
  #text(size: 10.5pt, weight: "bold", fill: accent, tracking: 0.05em, upper(it.body))
  #v(-0.62em)
  #line(length: 100%, stroke: 0.6pt + accent)
]

#let is-url(x) = type(x) == str and x.starts-with("http")
#let short(u) = u.replace("https://", "").replace("http://", "").replace("www.", "").trim("/", at: end)
#let sep = [ #h(0.25em)#text(fill: muted)[|]#h(0.25em) ]

#let entry(left, right, sub: "", subright: "") = block(above: 0.6em, below: 0.32em, breakable: false)[
  #text(weight: "bold", left) #h(1fr) #text(size: 9pt, fill: muted, right)
  #if sub != "" or subright != "" [
    \ #text(style: "italic", sub) #h(1fr) #text(size: 9pt, fill: muted, subright)
  ]
]

// ---- header ---------------------------------------------------------------
#align(center)[
  #text(size: 20pt, weight: "bold", fill: accent, d.person.name)
  #v(-0.45em)
  #let plain = (d.person.location, d.person.email, d.person.phone).filter(x => x != "" and x != none)
  #let links = d.person.links.values().filter(is-url).map(u => link(u, short(u)))
  #text(size: 9pt)[#(plain.map(x => [#x]) + links).join(sep)]
]

// ---- summary --------------------------------------------------------------
#if d.summary != "" [
  = Summary
  #d.summary
]

// ---- skills ---------------------------------------------------------------
#let skills(title) = [
#if d.skills.len() > 0 [
  #heading(level: 1, title)
  #for g in d.skills [
    #block(above: 0.28em, below: 0.28em)[#text(weight: "bold", g.category + ": ")#g.items.join(", ")]
  ]
]
]

#if not pubs-after-projects [#skills([Skills])]

// ---- education --------------------------------------------------------------
#let education = [
#if d.education.len() > 0 [
  = Education
  #for e in d.education [
    #entry(e.school, e.dates,
      sub: e.degree + if e.gpa != "" { ", GPA " + e.gpa } else { "" },
      subright: e.location)
    #let hon = e.at("honors", default: ())
    #if hon.len() > 0 [#hon.join(", ") \ ]
    #if e.details.len() > 0 { list(..e.details) }
  ]
]
]

// ---- awards -----------------------------------------------------------------
#let awards = d.at("awards", default: ())
#let award-section = [
#if awards.len() > 0 [
  = Awards
  #list(..awards.map(a => a.text))
]
]

#if pubs-after-projects [#education #award-section]

// ---- experience -------------------------------------------------------------
#if d.experience.len() > 0 [
  = Experience
  #for x in d.experience [
    #let adv = x.at("advisor", default: "")
    #entry(if adv != "" [#x.title, advised by #adv] else [#x.title], x.dates, sub: x.org, subright: x.location)
    #list(..x.bullets)
  ]
]

// ---- projects ---------------------------------------------------------------
#let pubs = d.at("publications", default: ())
#let citation(p) = [#let bp = p.at("byline_parts", default: none)
  #if bp != none [#bp.at(0)#strong(bp.at(1))#bp.at(2) ] else if p.at("byline", default: "") != "" [#p.byline ]#emph(p.title). #p.status.#if p.at("note", default: "") != "" [ #p.note]]
#if d.projects.len() > 0 or (pubs-in-projects and pubs.len() > 0) [
  = Projects
  #for p in d.projects [
    #let urls = p.links.values().filter(is-url)
    #let labels = pubs.filter(pub => pub.at("project_ref", default: none) != none
      and pub.project_ref == p.at("ref_id", default: none)).map(pub => pub.heading_status)
    #entry(
      [#p.heading#if labels.len() > 0 [#sep#text(weight: "regular", labels.join(" | "))]#if urls.len() > 0 [ #h(0.4em)#text(size: 8.5pt, weight: "regular", fill: muted)[#urls.map(u => link(u, short(u))).join(sep)]]],
      p.dates)
    #list(..p.bullets)
  ]
  #if pubs-in-projects [
    #for p in pubs [#block[ *Publication:* #citation(p) ]]
  ]
]

#if not pubs-after-projects [#education]

// ---- publications -----------------------------------------------------------
#if not pubs-in-projects and pubs.len() > 0 [
  = Publications
  #for p in pubs [#block(above: 0.28em, below: 0.28em)[#citation(p)]]
]

#if not pubs-after-projects [#award-section]

#if pubs-after-projects [#skills([Technical Skills])]
