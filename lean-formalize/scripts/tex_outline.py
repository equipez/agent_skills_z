#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Fast stdlib compiled-TeX outliner for Formal Papers.

Follows the active `\\input`/`\\include`/`\\subfile`/`\\import` graph from a
paper's main `.tex` entry point (stopping at `\\end{document}` and stripping `%`
comments, `\\begin{comment}`, and dead `\\iffalse` branches while preserving 1:1
line numbers), and emits compiled file order, custom macros, section/statement
spans with labels/proofs/refs, and figure/diagram assets.

Usage:
  python3 scripts/tex_outline.py [<slug_or_dir_or_tex>] [--repo-root DIR] [--out PATH] [--json]
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
import dataclasses
import json
from pathlib import Path
import re
import sys
from typing import Any, Sequence

MAX_INCLUDE_DEPTH = 16
FIGURE_EXTS = (".pdf", ".png", ".eps.png", ".ps.png", ".jpg", ".jpeg", ".eps", ".ps", ".svg", ".webp")
DIAGRAM_TEX_EXTS = (".tikz", ".pgf", ".pdf_tex", ".pstex_t")
NON_BODY_INPUT_EXTS = frozenset({
    ".bbl", ".bib", ".sty", ".cls", ".bst", ".clo", ".def", ".cfg", ".fd", ".aux", ".toc", ".out",
})
SYSTEM_TEX_INPUTS = frozenset((
    "amstex amsppt amssym amssymb amsmath amsfonts amscd latexsym xy xypic diagxy "
    "diagrams pb-diagram lamsarrow pb-lams epsf epsfig psfig pictex prepictex "
    "postpictex pstricks pst-node pst-plot pst-coil eplain harvmac lanlmac phyzzx "
    "jnl cyracc times color graphicx miniltx"
).split())

# Built-in theorem-like environment names -> (canonical_kind, is_core_claim).
BUILTIN_THEOREM_ENVS: dict[str, tuple[str, bool]] = {
    env: (kind, is_core)
    for kind, is_core, names in (
        ("Theorem", True, (
            "theorem thm theo theoreme théorème satz hauptsatz mainthm maintheorem thma thmb "
            "introthm introtheorem tetel teorema teo teor twierdzenie tw stelling теорема "
            "rtheorem dingli teiri 定理 主定理 정리"
        )),
        ("Lemma", True, (
            "lemma lem lemm lemme mainlem mainlemma keylemma sublemma segedtetel hilfssatz "
            "lema lemat лемма podlemma лема yinli hodai 引理 補題 보조정리"
        )),
        ("Proposition", True, (
            "proposition prop prp propn mainprop criterion allitas enonce énoncé proposicion "
            "proposición proposizione proposicao proposição stwierdzenie предложение predl "
            "predlozhenie утверждение utv utverzhdenie твердження mingti meidai 命题 命題 명제"
        )),
        ("Corollary", True, (
            "corollary cor coro corol korollar maincor kovetkezmeny folgerung corollaire "
            "corolario corolário corollario wniosek gevolg следствие sled sledstvie наслідок "
            "tuilun kei 推论 推論 系 따름정리 conclusion scholium porism"
        )),
        ("Definition", True, (
            "definition defn dfn defi defin def définition definicion definición definizione "
            "definicao definição definicja определение opr opred opredelenie означення "
            "dingyi teigi 定义 定義 정의"
        )),
        ("Conjecture", True, (
            "conjecture conj sejtes vermutung conjetura congettura conjectura hipoteza "
            "vermoeden гипотеза gipoteza 추측 caixiang yoso"
        )),
        ("Assumption", True, (
            "assumption assumptions assump assum asm hypothesis hypotheses hyp condition cond "
            "annahme voraussetzung hypothese hypothèse hipotesis hipótesis ipotesi hipotese "
            "hipótese условие uslovie"
        )),
        ("Axiom", True, "axiom postulate аксиома"),
        ("Setting", True, "setting setup"),
        ("Claim", True, (
            "claim clm subclaim behauptung afirmacion afirmación affermazione afirmacao "
            "afirmação affirmation"
        )),
        ("Fact", True, "fact fait"),
        ("Observation", True, "observation obs"),
        ("Property", True, "property eigenschaft propriete propriété свойство"),
        ("Problem", True, "problem задача"),
        ("Question", True, "question вопрос"),
        ("Algorithm", True, "algorithm"),
        ("Remark", False, (
            "remark remarks rem rmk rk note megjegyzes bemerkung remarque observacion "
            "observación osservazione observacao observação nota uwaga opmerking замечание "
            "zam zamechanie 주목 chuui"
        )),
        ("Example", False, (
            "example examples ex exa exmp pelda beispiel exemple ejemplo esempio exemplo "
            "przyklad voorbeeld пример primer 예제"
        )),
        ("Notation", False, "notation notations"),
        ("Convention", False, "convention conv"),
    )
    for env in names.split()
}

_HEADING_CLASSIFIERS: tuple[tuple[re.Pattern[str], str, bool], ...] = tuple(
    (re.compile(pat, re.I), kind, is_core)
    for pat, kind, is_core in (
        (r"(?:\b(?:theorem|thm|th[eé]or[eè]me|theoreme|hauptsatz|satz|s[aä]tze|teorema|twierdzenie|stelling|t[eé]tel|tetel|теорема|main\s+result)\b|主?定理|정리)", "Theorem", True),
        (r"(?:\b(?:lemma|lem|lemme|lema|lemat|hilfssatz|sublemma|podlemma|seg[eé]dt[eé]tel|segedtetel|лемма|лема)\b|補題|引理|보조정리)", "Lemma", True),
        (r"(?:\b(?:proposition|prop|proposici[oó]n|proposicion|proposizione|proposi[cç][aã]o|proposicao|[eé]nonc[eé]|enonce|stwierdzenie|criterion|[aá]ll[ií]t[aá]s|allitas|предложение|утверждение|твердження|predlozhenie|utverzhdenie)\b|命[题題]|명제)", "Proposition", True),
        (r"(?:\b(?:corollary|cor|corollaire|korollar|folgerung|corol[aá]rio|corollario|wniosek|gevolg|conclusion|scholium|porism|k[oö]vetkezm[eé]ny|kovetkezmeny|следствие|наслідок|sledstvie)\b|推[论論]|(?<![\u4e00-\u9fff])系(?![\u4e00-\u9fff])|따름정리)", "Corollary", True),
        (r"(?:\b(?:definition|defn|d[eé]finition|definici[oó]n|definicion|definizione|defini[cç][aã]o|definicao|definicja|defin[ií]ci[oó]|definicio|определение|означення|opredelenie)\b|定[义義]|정의)", "Definition", True),
        (r"(?:\b(?:conjecture|conj|conjetura|congettura|conjectura|vermutung|vermoeden|hipoteza|sejt[eé]s|sejtes|гипотеза|gipoteza)\b|予想|猜想|추측)", "Conjecture", True),
        (r"(?:\b(?:assumption|hypothesis|hypotheses|hypoth[eè]se|hypothese|hip[oó]tesis|hipotesis|ipotesi|hip[oó]tese|hipotese|annahme|voraussetzung|condition|standing|условие|предположение|uslovie)\b|仮定|假[设設])", "Assumption", True),
        (r"\b(?:axiom|axiome|axioma|postulate|аксиома)\b", "Axiom", True),
        (r"\b(?:(?:sub)?claim|behauptung|affirmation|afirmaci[oó]n|afirmacion|affermazione|afirma[cç][aã]o|afirmacao)\b", "Claim", True),
        (r"\b(?:fact|fait|hecho|fatto|fato|факт)\b", "Fact", True),
        (r"\b(?:observation|obs)\b", "Observation", True),
        (r"\b(?:property|propri[eé]t[eé]|propriete|eigenschaft|propiedad|propriet[aà]|propriedade|свойство)\b", "Property", True),
        (r"\b(?:setting|setup|framework)\b", "Setting", True),
        (r"\b(?:problem|probl[eè]me|problema|question|задача|вопрос)\b", "Problem", True),
        (r"\b(?:algorithm|algorithme|algoritmo|procedure|алгоритм)\b", "Algorithm", True),
        (r"(?:\b(?:remark|rem|remarque|bemerkung|observaci[oó]n|observacion|osservazione|observa[cç][aã]o|observacao|uwaga|opmerking|note|nota|warning|megjegyz[eé]s|megjegyzes|замечание|zamechanie)\b|注(?:记|記|释|釋|意)?|주목)", "Remark", False),
        (r"(?:\b(?:example|exemple|beispiel|ejemplo|esempio|exemplo|przyk[lł]ad|voorbeeld|p[eé]lda|pelda|пример|primer)\b|(?<![\u4e00-\u9fff])例|예제)", "Example", False),
        (r"\b(?:notation|notaci[oó]n|notazione|nota[cç][aã]o|convention|terminology|обозначени[ея])\b", "Notation", False),
    )
)

# Command-style theorem openers (`\theorem ...`, `\lemma ...`; excludes `\def` and `\note`).
BUILTIN_CMD_THEOREMS: dict[str, tuple[str, bool]] = {
    cmd: BUILTIN_THEOREM_ENVS[cmd]
    for cmd in (
        "theorem thm theoreme satz hauptsatz teorema tetel mainthm maintheorem "
        "lemma lem lemme lema sublemma hilfssatz "
        "proposition prop proposicion proposizione proposicao allitas "
        "corollary cor corollaire korollar folgerung corolario corollario kovetkezmeny "
        "claim subclaim fact conjecture conj conjetura congettura vermutung sejtes "
        "defn dfn assumption hypothesis"
    ).split()
}

_IGNORED_MACRO_NAMES = frozenset(
    f"\\{name}"
    for name in (
        "arraystretch baselinestretch theenumi labelenumi theequation thesection "
        "thesubsection thetheorem thefigure thetable qedsymbol proofname abstractname "
        "refname bibname figurename tablename"
    ).split()
)

_COMMENT_BEGIN_RE = re.compile(r"\\begin\s*\{\s*comment\s*\}")
_COMMENT_END_RE = re.compile(r"\\end\s*\{\s*comment\s*\}")
_END_DOC_RE = re.compile(
    r"\\end\s*\{\s*document\s*\}|\\(?:enddocument|bye|end)(?![A-Za-z@])"
)
_PLAIN_END_PREFIX_RE = re.compile(r"^\s*(?:\\(?:vfill|vfil|eject|supereject|par)\b\s*)*$")
_MACRO_DEF_PREFIX_RE = re.compile(
    r"\\(?:def|gdef|edef|xdef|let|futurelet|newcommand|renewcommand|providecommand"
    r"|csname|meaning|string|noexpand|expandafter)\*?\s*\{?\s*$"
)
_BEGIN_DOC_RE = re.compile(
    r"\\begin\s*\{\s*document\s*\}|\\(?:topmatter|document|enddocument|bye)(?![A-Za-z@])"
)
_DOCCLASS_RE = re.compile(
    r"\\(?:documentclass|documentstyle)\b|\\input\s+\{?\s*(?:amstex|amsppt|harvmac|eplain)\b"
)
_SUBFILE_CLS_RE = re.compile(r"\\documentclass(?:\[[^\]]*\])?\s*\{\s*(?:subfiles|standalone)\s*\}")
_IF_TOKEN_RE = re.compile(
    r"\\(?:newif\s*\\if[A-Za-z@]+|let\s*\\if[A-Za-z@]+|iffalse\b|if[A-Za-z@]+|else\b|fi\b)"
)
_INPUT_LINE_RE = re.compile(
    r"\\(?P<cmd>input|include|subfile|subimport\*?|import\*?)"
    r"(?:\s*\{\s*(?P<arg1>[^{}\n]+?)\s*\}(?:\s*\{\s*(?P<arg2>[^{}\n]+?)\s*\})?"
    r"|[ \t]+(?P<bare>[A-Za-z0-9_./-]+))"
)
_NEWTHEOREM_RE = re.compile(
    r"\\(?:sp)?newtheorem\*?\s*\{\s*(?P<env>[\w.*-]+)\s*\}"
    r"(?:\s*\[[^\]\n]*\])?\s*\{(?P<title>(?:[^{}\n]|\{[^{}\n]{0,48}\}){1,96})\}"
)
_DECLARETHEOREM_RE = re.compile(
    r"\\declaretheorem\*?(?:\s*\[(?P<opts>[^\]]*)\])?\s*\{\s*(?P<env>[\w.*-]+)\s*\}"
)
_MACRO_HEAD_RE = re.compile(
    r"\\(?P<cmd>newcommand|renewcommand|providecommand|DeclareMathOperator"
    r"|DeclarePairedDelimiter|def|gdef|edef|xdef)\*?"
    r"(?:\s*\{\s*(?P<bname>\\[A-Za-z@]+)\s*\}|\s*(?P<uname>\\[A-Za-z@]+))"
)
_AT_CONTROL_SEQ_RE = re.compile(r"\\[A-Za-z@]*@[A-Za-z@]*")
_LAYOUT_PLUMBING_MACRO_RE = re.compile(
    r"\\(?:marginpar|todo|textcolor|color\b|vspace|hspace|phantom|catcode"
    r"|newcount|newdimen|newskip|newbox|newtoks|newmuskip|newread|newwrite"
    r"|font\\|magnification|hsize|vsize|hoffset|voffset|pagewidth|pageheight"
    r"|baselineskip|lineskip|parindent|parskip|topmargin|oddsidemargin"
    r"|evensidemargin|textwidth|textheight|headheight|headsep|footheight|footskip"
    r"|vskip|hskip|kern|penalty|supereject|eject|vfill|vfil|hfil|hfill"
    r"|markboth|markright|pagestyle|thispagestyle|makeatletter|makeatother"
    r"|advance|multiply|divide|setbox|hbox|vbox|vtop)\b"
)
_MATH_BODY_HINT_RE = re.compile(
    r"\\(?:mathbb|mathcal|mathfrak|mathscr|mathsf|mathrm|mathbf|Bbb|Cal|frak"
    r"|operatorname|sum|prod|int|oint|frac|sqrt|otimes|oplus|to|mapsto"
    r"|rightarrow|leftarrow|hookrightarrow|subset|supset|cap|cup|wedge|vee"
    r"|partial|nabla|infty|alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta"
    r"|theta|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|varphi|chi|psi|omega"
    r"|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega|hom|Hom|ker|coker"
    r"|Spec|Proj|Aut|End|Ext|Tor|Gal|GL|SL|PGL|PSL|SO|SU)\b"
)
_ENV_BEGIN_ALIAS_BODY_RE = re.compile(
    r"^\s*\\begin\s*\{\s*(?P<env>[\w*]+)\s*\}"
    r"(?:\s*(?P<opt>\[#1\])|\s*(?P<lbl>\\label\s*\{\s*#1\s*\}))?"
    r"(?:\s*\\(?:it|sl|rm|em|itshape|slshape|upshape)\b)?\s*$"
)
_ENV_END_ALIAS_BODY_RE = re.compile(r"^\s*\\end\s*\{\s*(?P<env>[\w*]+)\s*\}\s*$")
_ENV_WRAP_ALIAS_BODY_RE = re.compile(
    r"^\s*\\begin\s*\{\s*(?P<env>[\w*]+)\s*\}"
    r"\s*(?:(?P<opt>\[#1\])\s*#2|(?P<lbl>\\label\s*\{\s*#1\s*\})\s*#2|#1)\s*"
    r"\\end\s*\{\s*(?P=env)\s*\}\s*$"
)
_CUSTOM_CMD_THM_BODY_RE = re.compile(
    r"\\(?:bf|textbf|sc|textsc|smc|bfseries)\b[^{}]{0,30}?"
    r"(?P<kw>Theorem|Th\\?['`^]eor\\?['`^]eme|Th[eé]or[eè]me|Satz"
    r"|T\\?'etel|T[eé]tel|Tetel|Lemma|Lemme|Hilfssatz|Sublemma"
    r"|Proposition|\\?'All\\?'(?:\\i\s*|i)t\\?'as|[AÁ]ll[ií]t[aá]s"
    r"|Corollary|Corollaire|Korollar|K\\?\"ovetkezm\\?'eny|K[oö]vetkezm[eé]ny"
    r"|Conclusion|Definition|D\\?'efinition|D[eé]finition"
    r"|Conjecture|Vermutung|Sejt\\?'es|Sejt[eé]s"
    r"|Claim|Subclaim|Fact|Observation|Assumption|Hypothesis|Axiom|Remark)\b"
)
_SECTION_HEAD_RE = re.compile(
    r"\\(?P<lvl>part|chapter|section|subsection|subsubsection|newsec|subsec)"
    r"(?P<star>\*?)\s*(?:\[[^\]]*\])?\s*\{"
)
_AMSTEX_HEAD_RE = re.compile(
    r"\\(?P<lvl>specialhead|head|subhead|subsubhead)\b(?:\s*\\nofrills\b)?(?P<body>.*?)\\end(?P=lvl)\b",
    re.DOTALL,
)
_PLAIN_BEGINSECTION_RE = re.compile(
    r"(?m)^[ \t]*\\beginsection[ \t]+(?P<title>[^\n]+?)(?:\\par\b|[ \t]*$)"
)
_TITLE_HEAD_RE = re.compile(r"\\title\s*(?:\[[^\]]*\])?\s*\{")
_AMSTEX_TITLE_RE = re.compile(
    r"\\title\b(?:\s*\\nofrills\b)?(?:\s*\[[^\]]*\])?(?!\s*\{)(?P<body>.*?)\\endtitle\b",
    re.DOTALL,
)
_PROCLAIM_RE = re.compile(r"\\proclaim(?![A-Za-z@])(?:\s*\\nofrills\b)?")
_ENDPROCLAIM_RE = re.compile(r"\\endproclaim(?![A-Za-z@])")
_PROCLAIM_ABBREV_RE = re.compile(
    r"(?i)(?:^|[\s(~])(?:cf|e\.g|i\.e|vs|etc|al|thm|lem|prop|cor|def|defn|rem|conj|sec|sect|ch|no|vol|fig|eq)$"
)
_AMSTEX_BLOCK_RE = re.compile(r"\\(?P<tag>definition|remark|example)(?![A-Za-z@])(?:\s*\\nofrills\b)?\s*\{")
_INLINE_BOLD_THM_RE = re.compile(
    r"(?m)^[ \t]*(?:\\(?:noindent|medskip|bigskip|smallskip|par)\b\s*)*"
    r"(?:\{\s*\\(?:bf|sc|smc|bfseries)\s+|\\(?:textbf|textsc)\s*\{\s*)"
    r"(?P<head>"
    r"(?:Theorem|Thm\.?|Th\\?['`^]\{?e\}?or\\?['`^]\{?e\}?me|Th[eé]or[eè]me"
    r"|Hauptsatz|Satz|Teorema|Twierdzenie|Stelling|T\\?'etel|T[eé]tel|Tetel"
    r"|Теорема|Lemma|Lem\.?|Lemme|Lema|Lemat|Hilfssatz|Sublemma|Лемма|Лема"
    r"|Proposition|Prop\.?|Proposici[oó]n|Proposizione|Proposi[cç][aã]o"
    r"|Stwierdzenie|[EÉ]nonc[eé]|Предложение|Утверждение|Твердження"
    r"|Corollary|Cor\.?|Corollaire|Korollar|Folgerung|Corol[aá]rio|Corollario"
    r"|Wniosek|Gevolg|Следствие|Наслідок"
    r"|Definition|Defn\.?|D\\?'\{?e\}?finition|D[eé]finition|Definici[oó]n"
    r"|Definizione|Defini[cç][aã]o|Definicja|Определение|Означення"
    r"|Conjecture|Conj\.?|Vermutung|Conjetura|Congettura|Hipoteza|Гипотеза"
    r"|Claim|Subclaim|Behauptung|Affirmation|Afirmaci[oó]n|Affermazione"
    r"|Fact|Fait|Observation|Assumption|Hypothesis|Hypoth[eè]se|Annahme"
    r"|Voraussetzung|Условие|Axiom|Remark|Rem\.?|Remarque|Bemerkung"
    r"|Observaci[oó]n|Osservazione|Uwaga|Замечание|Example|Exemple|Beispiel"
    r"|Ejemplo|Esempio|Пример|主?定理|引理|補題|命[题題]|推[论論]|定[义義]|(?<![\u4e00-\u9fff])系"
    r"|정리|보조정리|명제|따름정리|정의)"
    r"(?:[\s~]*[0-9A-Z]+(?:\.[0-9A-Z]+)*(?:'|\*)?)?"
    r"(?:\s*\((?:[^(){}\n]|\{[^{}\n]{0,64}\}){1,80}\))?"
    r")[.:]?\s*\}[.:]?(?:\s*\\(?:quad|qquad|enspace|,|;))?"
)
_PROOF_BEGIN_RE = re.compile(
    r"^\s*(\\begin\s*\{\s*(?P<penv>proof|preuve|d[eé]monstration|demonstration|beweis"
    r"|dimostrazione|demostraci[oó]n|demostracion|demonstra[cç][aã]o|demonstracao"
    r"|dow[oó]d|dowod|bewijs|bizony[ií]t[aá]s|dem|demo|dok"
    r"|доказательство|доведення|证明|証明)\*?\s*\})",
    re.IGNORECASE,
)
_DEMO_BEGIN_RE = re.compile(r"^\s*(\\demo(?![A-Za-z@])(?:\s*\\nofrills\b)?\s*\{[^{}]*\})")
_DEMO_END_RE = re.compile(r"\\enddemo(?![A-Za-z@])")
_PLAIN_PROOF_BEGIN_RE = re.compile(
    r"^\s*(\\(?:Proof|proof|pf|biz)(?![A-Za-z@])"
    r"|(?:\\(?:noindent|medskip|smallskip)\s*)*(?:\{\\(?:bf|it|sc|smc)\s+|\\(?:textbf|textit|emph)\s*\{\s*)"
    r"(?:(?:Proof|Bizony[ií]t[aá]s|Biz\\?'?ony\\?'?(?:\\i\s*|i)t\\?'?as"
    r"|D[eé]monstration|D\\?'\{?e\}?monstration|Preuve|Beweis|Dimostrazione"
    r"|Demostraci[oó]n|Demonstra[cç][aã]o|Dow[oó]d|Bewijs"
    r"|Доказательство|Доведення)\b|证明|証明|증명)[^{}]{0,25}\})"
)
_PLAIN_PROOF_END_RE = re.compile(r"\\(?:endproof|endpf|qed|QED|square|blacksquare|Box)(?![A-Za-z@])")
_PLAIN_PARA_BREAK_RE = re.compile(
    r"\n[ \t]*\n|\\(?:par|endproclaim|proclaim|demo|enddemo|head|subhead|subsubhead"
    r"|specialhead|beginsection|section|subsection|subsubsection|newsec|subsec"
    r"|topinsert|midinsert|pageinsert|bye|enddocument)(?![A-Za-z@])"
    r"|\\begin\s*\{\s*(?:proof|preuve|beweis|dem|demo|dok|доказательство|figure"
    r"|theorem|thm|theoreme|satz|teorema|теорема|lemma|lem|lemme|lema|hilfssatz|лемма"
    r"|proposition|prop|proposizione|proposicion|предложение|corollary|cor|corollaire"
    r"|korollar|corolario|следствие|definition|defn|определение|remark|rem|замечание)\b"
)
_APPENDIX_RE = re.compile(r"\\appendix\b")
_ENV_BEGIN_RE = re.compile(r"\\begin\s*\{\s*(?P<env>[\w.*-]+)\s*\}")
_LABEL_RE = re.compile(r"\\label\s*\{\s*([^{}\s]+)\s*\}")
_REF_RE = re.compile(r"\\(?:eq|c|C|auto|name)?ref\s*\{\s*([^{}]+?)\s*\}")
_INCLUDEGRAPHICS_RE = re.compile(r"\\includegraphics\*?(?:\s*\[[^\]]*\])?\s*\{\s*([^{}]+?)\s*\}")
_LEGACY_PS_RES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\\(?:epsfbox|epsffile)(?:\s*\[[^\]]*\])?\s*\{\s*([^{}\s]+)\s*\}"), "\\epsfbox"),
    (re.compile(r"\\(?:psfig|epsfig)\s*\{\s*(?:[^{}]*?,)?\s*(?:figure|file)\s*=\s*\"?([^\",}\s]+)\"?"), "\\psfig"),
    (re.compile(r"\\special\s*\{[^{}]*?\b(?:psfile|epsf)\s*=\s*\"?([^\",}\s]+)\"?"), "\\special"),
)
_AMSTEX_INSERT_RE = re.compile(
    r"\\(?P<ins>topinsert|midinsert|pageinsert)(?![A-Za-z@])(?P<body>.*?)\\endinsert(?![A-Za-z@])",
    re.DOTALL,
)
_AMSTEX_CAPTION_RE = re.compile(
    r"\\(?:botcaption|topcaption)\s*\{(?P<head>[^{}]*)\}(?P<body>.*?)\\endcaption\b",
    re.DOTALL,
)
_TIKZ_ENV_RE = re.compile(r"\\begin\s*\{\s*(?:tikzpicture|tikzcd)\s*\}")
_AMSTEX_CD_RE = re.compile(r"\\CD(?![A-Za-z@])(?P<body>.*?)\\endCD(?![A-Za-z@])", re.DOTALL)
_XYMATRIX_RE = re.compile(r"\\xymatrix(?:@[A-Za-z0-9_+=!./*^()\-]+|\s*\[[^\]]*\])*\s*\{")
_PICTEX_RE = re.compile(r"\\beginpicture(?![A-Za-z@])(?P<body>.*?)\\endpicture(?![A-Za-z@])", re.DOTALL)
_DIAGXY_BFIG_RE = re.compile(r"\\bfig(?![A-Za-z@])(?P<body>.*?)\\efig(?![A-Za-z@])", re.DOTALL)
_DIAGXY_PRIM_RE = re.compile(
    r"\\(?:(?:morphism|Atriangle|Vtriangle|Ctriangle|Dtriangle|ptriangle|qtriangle"
    r"|dtriangle|btriangle|Atrianglepair|pullback|iiixiii|iiixii|toleft|toright)"
    r"(?![A-Za-z@])(?=[ \t]*[\[(/<{|])"
    r"|square(?![A-Za-z@])(?=[ \t]*(?:\([^)\n]*\)|/[^/\n]*/|<[^>\n]*>|\|[a-z]+\|)*[ \t]*\[[^\]\n]*`))"
)
_FIGURE_ENVS = frozenset({"figure", "figure*", "wrapfigure", "SCfigure"})
_INLINE_DIAGRAM_META: dict[str, tuple[str, str]] = {
    "CD": ("[inline amscd CD]", ""),
    "picture": ("[inline picture]", "(LaTeX picture diagram)"),
    "picture*": ("[inline picture]", "(LaTeX picture diagram)"),
    "xy": ("[inline xymatrix]", "(xy-pic diagram)"),
}
_AMSTEX_BLOCK_KINDS = {
    "definition": ("Definition", True), "remark": ("Remark", False), "example": ("Example", False),
}
_AMSTEX_HEAD_LEVELS = {
    "specialhead": "section", "head": "section", "subhead": "subsection", "subsubhead": "subsubsection",
}
_TOP_LEVEL_SECTION_KINDS = frozenset(
    {"part", "chapter", "appendix", "section", "section*", "appendix-section"}
)
_CORE_INVENTORY_KINDS = frozenset({
    "Theorem", "Proposition", "Corollary", "Lemma", "Definition",
    "Conjecture", "Assumption", "Axiom", "Claim", "Fact",
})

_TEX_ENC_DECL_RE = re.compile(
    rb"(?:\\usepackage\s*\[\s*([^\]]{1,60})\s*\]\s*\{\s*(?:inputenc|inputenx|CJK)\s*\}"
    rb"|\\inputencoding\s*\{\s*([^}]{1,40})\s*\}"
    rb"|\\begin\s*\{\s*CJK\*?\s*\}\s*\{\s*([^}]{1,30})\s*\}"
    rb"|%\s*!TEX\s+encoding\s*=\s*([A-Za-z0-9_.-]+)"
    rb"|%[^\n]{0,40}coding[:=]\s*([A-Za-z0-9_.-]+))",
    re.IGNORECASE,
)
_INPUTENC_MAP: dict[str, str] = {
    alias: codec
    for codec, aliases in (
        ("utf-8", "utf8 utf8x utf-8"),
        ("cp1251", "cp1251 windows-1251"),
        ("koi8-r", "koi8-r koi8r"),
        ("koi8-u", "koi8-u koi8u"),
        ("cp866", "cp866 ibm866"),
        ("iso-8859-5", "iso88595 iso-8859-5"),
        ("mac_cyrillic", "maccyr macukr"),
        ("iso-8859-2", "latin2 iso-8859-2 il2"),
        ("cp1250", "cp1250 windows-1250"),
        ("cp1252", "latin1 iso-8859-1 ansinew cp1252"),
        ("iso-8859-15", "latin9 iso-8859-15"),
        ("mac_roman", "applemac macroman"),
        ("iso-8859-9", "latin5"),
        ("cp1254", "cp1254"),
        ("iso-8859-7", "iso-8859-7"),
        ("cp1253", "cp1253"),
        ("gb18030", "gb gbk gb2312 gb18030 euc-cn"),
        ("big5", "bg5 big5 cp950"),
        ("euc_jp", "euc-jp eucjp ujis"),
        ("cp932", "sjis shift_jis shift-jis cp932"),
        ("iso2022_jp", "jis iso-2022-jp"),
        ("euc_kr", "ks euc-kr"),
        ("cp949", "cp949"),
    )
    for alias in aliases.split()
}
_HIGH_BYTE_RUN_RE = re.compile(rb"[\x80-\xff]{3,}")
_CP1251_COMMON = frozenset({0xE0, 0xE5, 0xE8, 0xEA, 0xEB, 0xED, 0xEE, 0xF0, 0xF1, 0xF2})
_KOI8R_COMMON = frozenset({0xC1, 0xC5, 0xC9, 0xCB, 0xCC, 0xCE, 0xCF, 0xD2, 0xD3, 0xD4})
_TEX_ACCENT_PAIRS = (
    (r"\'e", "é"), (r"\'E", "É"), (r"\`e", "è"), (r"\`E", "È"), (r"\^e", "ê"), (r"\"e", "ë"),
    (r"\'a", "á"), (r"\'A", "Á"), (r"\`a", "à"), (r"\~a", "ã"), (r"\"a", "ä"), (r"\"A", "Ä"),
    (r"\'i", "í"), (r"\'\i ", "í"), (r"\'\i", "í"),
    (r"\'o", "ó"), (r"\'O", "Ó"), (r"\~o", "õ"), (r"\"o", "ö"), (r"\"O", "Ö"), (r"\H{o}", "ő"),
    (r"\'u", "ú"), (r"\"u", "ü"), (r"\"U", "Ü"), (r"\H{u}", "ű"),
    (r"\c{c}", "ç"), (r"\c c", "ç"), (r"\~n", "ñ"),
    (r"\'s", "ś"), (r"\'c", "ć"), (r"\'n", "ń"), (r"\'z", "ź"), (r"\.z", "ż"),
    (r"\l{}", "ł"), (r"\l ", "ł"),
)


@dataclasses.dataclass
class _EnvAliases:
  begin_map: dict[str, tuple[str, str]] = dataclasses.field(default_factory=dict)
  end_map: dict[str, str] = dataclasses.field(default_factory=dict)
  wrap_map: dict[str, tuple[str, str]] = dataclasses.field(default_factory=dict)
  proclaim_aliases: set[str] = dataclasses.field(default_factory=set)
  cmd_theorems: dict[str, tuple[str, bool]] = dataclasses.field(default_factory=dict)
  redefined_cmds: set[str] = dataclasses.field(default_factory=set)


def _try_decode(raw: bytes, *encodings: str) -> str | None:
  for enc in encodings:
    try:
      return raw.decode(enc).replace("\r\n", "\n").replace("\r", "\n")
    except (LookupError, UnicodeDecodeError):
      pass
  return None


def _decode_cyrillic(raw: bytes, sample: Sequence[int], ratio: float = 1.0) -> str:
  c1251 = sum((0xE0 <= b <= 0xFF) + (b in _CP1251_COMMON) for b in sample)
  ckoi8 = sum((0xC0 <= b <= 0xDF) + (b in _KOI8R_COMMON) for b in sample)
  enc = "koi8-r" if ckoi8 > c1251 * ratio else "cp1251"
  return raw.decode(enc, errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def decode_tex_bytes(raw: bytes) -> str:
  """Decodes `.tex` bytes: BOM -> ISO-2022-JP -> UTF-8 -> inputenc -> CJK/Cyrillic -> CP1252/Latin-1."""
  if raw.startswith(b"\xef\xbb\xbf"):
    raw = raw[3:]
  elif raw.startswith(b"\xff\xfe") and (s := _try_decode(raw[2:], "utf-16-le")) is not None:
    return s
  elif raw.startswith(b"\xfe\xff") and (s := _try_decode(raw[2:], "utf-16-be")) is not None:
    return s

  if any(seq in raw for seq in (b"\x1b$B", b"\x1b$@", b"\x1b$(D")):
    if (s := _try_decode(raw, "iso2022_jp")) is not None:
      return s
  if (s := _try_decode(raw, "utf-8")) is not None:
    return s

  head = raw[:16384]
  for m in _TEX_ENC_DECL_RE.finditer(head):
    toks = next((g for g in m.groups() if g), b"").decode("ascii", "ignore").lower().replace(" ", "").split(",")
    codecs = [c for t in reversed(toks) if (c := _INPUTENC_MAP.get(t)) and c != "utf-8"]
    if codecs and (s := _try_decode(raw, *codecs)) is not None:
      return s

  head_low = head.lower()
  hi = [b for b in raw[:65536] if b >= 0x80]
  if re.search(rb"\b(?:russian|ukrainian|bulgarian|belarusian|t2a|lcy)\b", head_low):
    return _decode_cyrillic(raw, hi, 1.1)
  for pat, encs in (
      (rb"\b(?:polish|czech|slovak|hungarian|magyar|croatian|slovenian|romanian)\b", ("iso-8859-2", "cp1250")),
      (rb"\b(?:u?jarticle|jsarticle|u?jbook|jsbook|u?jreport|ltjsarticle|platex|kanji)\b", ("euc_jp", "cp932")),
      (rb"\\(?:begin\s*\{\s*cjk|usepackage[^{\n]*\{\s*(?:ctex|cjk|xecjk)|documentclass[^{\n]*\{\s*ctex)",
       ("gb18030", "big5", "euc_jp", "cp932", "euc_kr")),
  ):
    if re.search(pat, head_low) and (s := _try_decode(raw, *encs)) is not None:
      return s

  run_bytes = b"".join(_HIGH_BYTE_RUN_RE.findall(raw[:65536]))
  if len(hi) >= 12:
    if (t_jp := _try_decode(raw, "euc_jp")) is not None and sum("\u3040" <= c <= "\u30ff" for c in t_jp) >= 3:
      return t_jp
    if len(run_bytes) >= 12 and all(0xC0 <= b <= 0xFF or b in (0xA3, 0xA8, 0xB3, 0xB8) for b in run_bytes):
      return _decode_cyrillic(raw, run_bytes)
    if len(run_bytes) >= 16:
      for enc, lo_c, hi_c, no_pua in (
          ("gb18030", "\u4e00", "\u9fff", True),
          ("big5", "\u4e00", "\u9fff", False),
          ("cp932", "\u3040", "\u30ff", False),
      ):
        if (
            (cand := _try_decode(raw, enc)) is not None
            and sum(lo_c <= c <= hi_c for c in cand) >= 4
            and not (no_pua and any("\ue000" <= c <= "\uf8ff" for c in cand))
        ):
          return cand

  return _try_decode(raw, "cp1252") or raw.decode("latin-1", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def read_tex_file(path: Path) -> str:
  return decode_tex_bytes(path.read_bytes())


def _strip_line_comment(line: str) -> str:
  idx = line.find("%")
  while idx >= 0:
    k = idx - 1
    while k >= 0 and line[k] == "\\":
      k -= 1
    if (idx - 1 - k) % 2 == 0:
      return line[:idx]
    idx = line.find("%", idx + 1)
  return line


def scrub_compiled_lines(raw_text: str) -> tuple[list[str], int | None, int, bool]:
  """Strips comments and dead `\\iffalse` branches, stopping at `\\end{document}` with 1:1 lines."""
  raw_lines = raw_text.split("\n")
  out: list[str] = []
  in_comment = False
  if_stack: list[bool] = []

  for lineno, raw_ln in enumerate(raw_lines, start=1):
    ln = _strip_line_comment(raw_ln)
    if in_comment:
      if (m_end := _COMMENT_END_RE.search(ln)) is None:
        out.append("")
        continue
      in_comment, ln = False, ln[m_end.end() :]

    while (m_beg := _COMMENT_BEGIN_RE.search(ln)) is not None:
      if (m_end := _COMMENT_END_RE.search(ln, m_beg.end())) is not None:
        ln = f"{ln[:m_beg.start()]} {ln[m_end.end():]}"
      else:
        ln, in_comment = ln[: m_beg.start()], True
        break

    if if_stack or "\\if" in ln:
      kept: list[str] = []
      pos = 0
      for tm in _IF_TOKEN_RE.finditer(ln):
        active = all(if_stack)
        if active and tm.start() > pos:
          kept.append(ln[pos : tm.start()])
        tok = tm.group(0)
        if tok.startswith(("\\newif", "\\let")):
          if active:
            kept.append(tok)
        elif tok == "\\iffalse":
          if_stack.append(False)
        elif tok == "\\else":
          if if_stack and not if_stack[-1]:
            if_stack[-1] = True
        elif tok == "\\fi":
          if if_stack:
            if_stack.pop()
        elif if_stack:
          if_stack.append(True)
        elif active:
          kept.append(tok)
        pos = tm.end()
      if all(if_stack) and pos < len(ln):
        kept.append(ln[pos:])
      ln = "".join(kept)

    for m_doc in _END_DOC_RE.finditer(ln):
      before, after = ln[: m_doc.start()], ln[m_doc.end() :].strip()
      if _MACRO_DEF_PREFIX_RE.search(before):
        continue
      if m_doc.group(0) == r"\end":
        if after or not _PLAIN_END_PREFIX_RE.match(before):
          continue
        if next((r.lstrip() for r in raw_lines[lineno:] if r.strip()), "").startswith("{"):
          continue
        prior = "\n".join(out)
        if prior.count("{") > prior.count("}"):
          continue
      out.append(before)
      ignored = sum(1 for r in raw_lines[lineno:] if r.strip()) + bool(after)
      return out, lineno, ignored, True

    out.append(ln)
  return out, None, 0, False


def _line_starts(lines: Sequence[str]) -> tuple[str, list[int]]:
  starts = [0]
  for ln in lines[:-1]:
    starts.append(starts[-1] + len(ln) + 1)
  return "\n".join(lines), starts


def _read_braced(text: str, open_idx: int, max_chars: int = 4000) -> tuple[str, int] | None:
  if open_idx >= len(text) or text[open_idx] != "{":
    return None
  depth, i, limit = 1, open_idx + 1, min(len(text), open_idx + 1 + max_chars)
  while i < limit:
    ch = text[i]
    if ch == "\\":
      i += 2
      continue
    if ch == "{":
      depth += 1
    elif ch == "}":
      depth -= 1
      if depth == 0:
        return text[open_idx + 1 : i], i + 1
    i += 1
  return None


def _read_bracketed(text: str, open_idx: int, max_chars: int = 600) -> tuple[str, int] | None:
  if open_idx >= len(text) or text[open_idx] != "[":
    return None
  b_depth, c_depth, i, limit = 1, 0, open_idx + 1, min(len(text), open_idx + 1 + max_chars)
  while i < limit:
    ch = text[i]
    if ch == "\\":
      i += 2
      continue
    if ch == "{":
      c_depth += 1
    elif ch == "}" and c_depth > 0:
      c_depth -= 1
    elif c_depth == 0 and ch in "[]":
      b_depth += 1 if ch == "[" else -1
      if b_depth == 0:
        return text[open_idx + 1 : i], i + 1
    i += 1
  return None


def _skip_ws(text: str, idx: int) -> int:
  n = len(text)
  while idx < n and text[idx] in " \t\n":
    idx += 1
  return idx


def _compact(s: str, max_len: int = 96) -> str:
  cleaned = " ".join(s.split())
  return cleaned[: max_len - 1].rstrip() + "…" if len(cleaned) > max_len else cleaned


def _clean_preview(body: str, max_len: int = 96) -> str:
  s = _LABEL_RE.sub("", body)
  s = re.sub(r"\\(?:index|footnote)\s*\{[^{}]*\}", "", s)
  s = re.sub(r"\\(?:noindent|smallskip|medskip|bigskip|par)\b", " ", s)
  return _compact(s, max_len)


def _uniq(seq: Sequence[str]) -> list[str]:
  return list(dict.fromkeys(seq))


def _in_src(src_resolved: Path, cand: Path) -> bool:
  return cand == src_resolved or src_resolved in cand.parents


def _source_dir_and_label(dir_path: Path) -> tuple[Path, str]:
  res = dir_path.resolve()
  if res.name == ".source":
    return res, res.parent.name or "source"
  dot_src = res / ".source"
  if dot_src.is_dir() and not any(p.is_file() and not p.name.startswith(".") for p in res.glob("*.tex")):
    return dot_src.resolve(), res.name
  return res, res.name


def resolve_target(raw_target: str, repo_root: Path) -> tuple[Path, Path | None, str]:
  """Resolves `[slug_or_dir_or_tex]` -> `(source_dir, explicit_main_tex, label)`."""
  cleaned = raw_target.strip()
  if not cleaned:
    for base in (repo_root, Path.cwd()):
      if (base / ".source").is_dir():
        sdir, lbl = _source_dir_and_label(base / ".source")
        return sdir, None, lbl
    raise FileNotFoundError(
        f"No `.source/` directory under `{repo_root}`; pass a `.source` dir, `.tex` file, or slug."
    )

  for cand in (Path(cleaned), repo_root / cleaned):
    if cand.is_file():
      res = cand.resolve()
      lbl = res.parent.parent.name if res.parent.name == ".source" else res.parent.name
      return res.parent, res, lbl or res.stem
    if cand.is_dir():
      sdir, lbl = _source_dir_and_label(cand)
      return sdir, None, lbl

  slug = cleaned.strip("/")
  bare = slug.removeprefix("arxiv-")
  under = bare.replace("/", "_")
  if (repo_root / ".source").is_dir() and repo_root.name in {slug, bare, under, bare.replace("/", "-")}:
    return (repo_root / ".source").resolve(), None, slug

  m_yy = re.match(r"^(?:[a-z-]+/)?(\d{2})\d{2}", bare)
  yr = (f"19{m_yy.group(1)}" if int(m_yy.group(1)) >= 91 else f"20{m_yy.group(1)}") if m_yy else ""
  rels = (
      f"arxiv/{bare}/.source", f"arxiv/{under}/.source",
      *((f"{yr}/arxiv/{bare}/.source", f"{yr}/arxiv/{under}/.source") if yr else ()),
      f"journals/{slug}/.source", f"books/{slug}/.source", f"other/{slug}/.source",
      f"source/Papers/{slug}", f"source/Papers/arxiv-{slug}",
      f"source/Papers/arxiv-{slug.replace('/', '-')}",
  )
  for rel in rels:
    if (d := repo_root / rel).is_dir():
      return d.resolve(), None, (d.name if rel.startswith("source/Papers/") else slug)

  raise FileNotFoundError(
      f"Could not find source directory or `.tex` file for {raw_target!r} under `{repo_root}`."
  )


def _resolve_input_path(
    source_dir: Path, root_dir: Path, cur_dir: Path, m: re.Match[str]
) -> tuple[Path | None, str, str]:
  """Resolves an `\\input`/`\\include` match to `(path_or_None, 'tex'|'diagram'|'skip'|'missing', raw_ref)`."""
  cmd, arg1, arg2, bare = m.group("cmd"), m.group("arg1"), m.group("arg2"), m.group("bare")
  if cmd.startswith(("import", "subimport")) and arg1 is not None and arg2 is not None:
    raw_ref, bases = f"{arg1.rstrip('/')}/{arg2.lstrip('/')}", (cur_dir, root_dir, source_dir)
  else:
    raw_ref, bases = (arg1 or bare or "").strip(), (root_dir, cur_dir, source_dir)
  if not raw_ref or "\\" in raw_ref:
    return None, "skip", raw_ref

  raw_p = Path(raw_ref)
  ext_l = raw_p.suffix.lower()
  if raw_p.name in ("common_preamble.tex", "common_preamble") or ext_l in NON_BODY_INPUT_EXTS:
    return None, "skip", raw_ref

  is_diag = ext_l in DIAGRAM_TEX_EXTS
  src_resolved = source_dir.resolve()
  for base in bases:
    for nc in (raw_ref,) if ext_l else (raw_ref, f"{raw_ref}.tex"):
      cand = (base / nc).resolve()
      if _in_src(src_resolved, cand) and cand.is_file():
        csuf = cand.suffix.lower()
        if is_diag or csuf in DIAGRAM_TEX_EXTS:
          return cand, "diagram", raw_ref
        return (None, "skip", raw_ref) if csuf in NON_BODY_INPUT_EXTS else (cand, "tex", raw_ref)
  if is_diag:
    return None, "diagram", raw_ref
  if "/" not in raw_ref and raw_p.stem.lower() in SYSTEM_TEX_INPUTS:
    return None, "skip", raw_ref
  return None, "missing", raw_ref


_PREFERRED_MAIN_STEMS = frozenset({"main", "paper", "ms", "article", "manuscript", "root"})
_AUX_MAIN_PREFIXES = (
    "supplement", "supp", "appendix", "response", "rebuttal",
    "cover", "preamble", "macros", "notation", "commands", "defs",
)


def detect_main_tex(source_dir: Path) -> Path | None:
  """Detects the primary compiled `.tex` entry point inside `source_dir`."""
  tex_files = sorted(p for p in source_dir.rglob("*.tex") if p.is_file() and not p.name.startswith("."))
  if len(tex_files) <= 1:
    return tex_files[0].resolve() if tex_files else None

  scrubbed_map: dict[Path, str] = {}
  included: set[Path] = set()
  for tf in tex_files:
    try:
      scr = "\n".join(_strip_line_comment(ln) for ln in read_tex_file(tf).split("\n"))
    except OSError:
      continue
    scrubbed_map[tf] = scr
    for m_in in _INPUT_LINE_RE.finditer(scr):
      child_p, kind, _ = _resolve_input_path(source_dir, tf.parent, tf.parent, m_in)
      if kind == "tex" and child_p is not None and child_p != tf.resolve():
        included.add(child_p)

  def _score(tf: Path) -> int:
    scr = scrubbed_map.get(tf)
    if scr is None:
      return -10**9
    stem_l = tf.stem.lower()
    has_cls = bool(_DOCCLASS_RE.search(scr))
    return (
        1000 * has_cls
        - 450 * (has_cls and bool(_SUBFILE_CLS_RE.search(scr)))
        + 1000 * bool(_BEGIN_DOC_RE.search(scr))
        - 600 * (tf.resolve() in included)
        + 220 * (stem_l in _PREFERRED_MAIN_STEMS)
        - 250 * stem_l.startswith(_AUX_MAIN_PREFIXES)
        + 80 * (tf.parent == source_dir)
        + 25 * min(40, len(_INPUT_LINE_RE.findall(scr)))
        + min(120, len(scr) // 1000)
    )

  return max(tex_files, key=_score).resolve()


def _classify_env(env_name: str, custom_envs: dict[str, tuple[str, bool]]) -> tuple[str, bool] | None:
  key = env_name.strip()
  base = key.removesuffix("*")
  low = base.lower()
  return custom_envs.get(key) or custom_envs.get(base) or custom_envs.get(low) or BUILTIN_THEOREM_ENVS.get(low)


def _classify_heading(heading: str, fallback_env: str) -> tuple[str, bool]:
  out = re.sub(r"\\(['`^\"~.])\s*\{\s*\\?([A-Za-z])\s*\}", r"\\\1\2", heading)
  for src, dst in _TEX_ACCENT_PAIRS:
    out = out.replace(src, dst)
  out = re.sub(r"\{\\'\\?i\}", "í", out)
  out = re.sub(r"\\(?:c|k|v|u|H|b|d)\s*\{\s*([A-Za-z])\s*\}", r"\1", out)
  out = re.sub(r"\\['`^\"~.]\s*\{?\s*([A-Za-z])\s*\}?", r"\1", out)
  clean = re.sub(r"\\[A-Za-z]+\s*", " ", out.replace("{", " ").replace("}", " ")).strip()
  for rx, kind, is_core in _HEADING_CLASSIFIERS:
    if rx.search(clean):
      return kind, is_core
  if clean:
    return _compact(re.sub(r"^[\s§0-9.()'-]+", "", clean).strip() or clean, 28), True
  return fallback_env.rstrip("*").capitalize(), True


def _extract_custom_theorems(text: str, custom_envs: dict[str, tuple[str, bool]]) -> None:
  for m in _NEWTHEOREM_RE.finditer(text):
    env = m.group("env").strip()
    custom_envs[env] = _classify_heading(m.group("title").strip(), env)
    custom_envs.setdefault(env.lower(), custom_envs[env])
  for m in _DECLARETHEOREM_RE.finditer(text):
    env = m.group("env").strip()
    nm = re.search(r"\bname\s*=\s*(?:\{([^{}]+)\}|([^,\]]+))", m.group("opts") or "")
    custom_envs[env] = _classify_heading((nm.group(1) or nm.group(2)).strip() if nm else env, env)
    custom_envs.setdefault(env.lower(), custom_envs[env])


def _extract_macros(
    rel_path: str, text: str, starts: Sequence[int], seen_macros: set[str],
    macros_out: list[dict[str, Any]], aliases: _EnvAliases,
) -> None:
  def _redef(cmd_name: str) -> None:
    if (bare := cmd_name.lstrip("\\")) and bare not in aliases.cmd_theorems:
      aliases.redefined_cmds.add(bare)

  for m in _MACRO_HEAD_RE.finditer(text):
    cmd = m.group("cmd")
    name = (m.group("bname") or m.group("uname") or "").strip()
    if not name or "@" in name or name in _IGNORED_MACRO_NAMES:
      continue
    pos = _skip_ws(text, m.end())
    n_args, arity = 0, ""

    if cmd in ("def", "gdef", "edef", "xdef"):
      param_m = re.match(r"(?:#[1-9])*", text[pos:])
      params = param_m.group(0) if param_m else ""
      if (br := _read_braced(text, pos + len(params), 800)) is None:
        continue
      n_args = len(params) // 2
      arity = f"[{n_args}]" if n_args else ""
      raw_body, body = br[0], _compact(br[0], 84)
    elif cmd == "DeclarePairedDelimiter":
      if (b1 := _read_braced(text, pos, 120)) is None or (b2 := _read_braced(text, _skip_ws(text, b1[1]), 120)) is None:
        continue
      n_args, arity, raw_body = 1, "[1]", f"{b1[0]} #1 {b2[0]}"
      body = _compact(raw_body, 84)
    elif cmd == "DeclareMathOperator":
      if (br := _read_braced(text, pos, 240)) is None:
        continue
      raw_body, body = br[0], f"op({_compact(br[0], 72)})"
    else:
      if (opt1 := _read_bracketed(text, pos, 40)) is not None:
        if opt1[0].strip().isdigit() and (n_args := int(opt1[0].strip())) > 0:
          arity = f"[{n_args}]"
        pos = _skip_ws(text, opt1[1])
        if (opt2 := _read_bracketed(text, pos, 160)) is not None:
          pos = _skip_ws(text, opt2[1])
      if (br := _read_braced(text, pos, 800)) is None:
        continue
      raw_body, body = br[0], _compact(br[0], 84)

    if cmd in ("def", "gdef", "newcommand", "renewcommand", "providecommand"):
      if n_args in (1, 2) and (wm := _ENV_WRAP_ALIAS_BODY_RE.match(raw_body)):
        aliases.wrap_map[name] = (
            wm.group("env"), "opt_body2" if wm.group("opt") else ("lbl_body2" if wm.group("lbl") else "body1")
        )
      elif n_args in (0, 1) and (bm := _ENV_BEGIN_ALIAS_BODY_RE.match(raw_body)):
        bmode = "opt1" if (n_args and bm.group("opt")) else ("lbl1" if (n_args and bm.group("lbl")) else "plain")
        if n_args == 0 or bmode != "plain":
          aliases.begin_map[name] = (bm.group("env"), bmode)
      elif n_args == 0 and (em := _ENV_END_ALIAS_BODY_RE.match(raw_body)):
        aliases.end_map[name] = em.group("env")
        continue
      elif n_args == 0 and re.match(r"^\s*\\proclaim\s*$", raw_body):
        aliases.proclaim_aliases.add(name)
      elif n_args <= 2 and "@" not in raw_body and (cm := _CUSTOM_CMD_THM_BODY_RE.search(raw_body)):
        if (bare := name.lstrip("\\")) and bare not in ("section", "subsection", "proof", "pf"):
          aliases.cmd_theorems[bare] = _classify_heading(cm.group("kw"), bare)
          aliases.redefined_cmds.discard(bare)
      else:
        _redef(name)
    else:
      _redef(name)

    if (
        body and name not in seen_macros and not _AT_CONTROL_SEQ_RE.search(raw_body)
        and not (_LAYOUT_PLUMBING_MACRO_RE.search(raw_body) and not _MATH_BODY_HINT_RE.search(raw_body))
    ):
      seen_macros.add(name)
      macros_out.append({
          "name": name, "arity": arity, "body": body, "file": rel_path, "line": bisect_right(starts, m.start()),
      })

  for lm in re.finditer(r"\\let\s*(?P<lhs>\\[A-Za-z@]+)\s*=?\s*(?P<rhs>\\[A-Za-z@]+)\b", text):
    lhs, rhs = lm.group("lhs"), lm.group("rhs")
    if "@" not in lhs:
      aliases.proclaim_aliases.add(lhs) if rhs == r"\proclaim" else _redef(lhs)
    if "@" not in lhs and "@" not in rhs and lhs not in _IGNORED_MACRO_NAMES and lhs not in seen_macros and not lhs.startswith(r"\if"):
      seen_macros.add(lhs)
      macros_out.append({
          "name": lhs, "arity": "", "body": rhs, "file": rel_path, "line": bisect_right(starts, lm.start()),
      })


def _expand_aliases_line_preserving(
    text: str, def_spans: Sequence[tuple[int, int]], aliases: _EnvAliases
) -> str:
  """Expands 0-arg/1-arg env & `\\proclaim` aliases while keeping exact 1:1 `\\n` counts."""
  names = set(aliases.begin_map) | set(aliases.end_map) | set(aliases.wrap_map) | set(aliases.proclaim_aliases)
  if not names:
    return text

  def _arg(off: int, cap: int) -> tuple[str, tuple[str, int] | None]:
    p = _skip_ws(text, off)
    return "\n" * text[off:p].count("\n"), _read_braced(text, p, cap)

  alt = "|".join(re.escape(nm) for nm in sorted(names, key=len, reverse=True))
  out: list[str] = []
  cur = 0
  for m in re.finditer(rf"({alt})(?![A-Za-z@])", text):
    if m.start() < cur or any(a <= m.start() < b for a, b in def_spans):
      continue
    if _MACRO_DEF_PREFIX_RE.search(text[max(0, m.start() - 32) : m.start()]):
      continue
    cmd = m.group(1)
    out.append(text[cur : m.start()])
    cur = m.end()
    if cmd in aliases.proclaim_aliases:
      out.append(r"\proclaim")
    elif cmd in aliases.end_map:
      out.append(rf"\end{{{aliases.end_map[cmd]}}}")
    elif cmd in aliases.begin_map:
      env, bmode = aliases.begin_map[cmd]
      ws1, br1 = ("", None) if bmode == "plain" else _arg(cur, 300)
      if br1 is None:
        out.append(rf"\begin{{{env}}}")
      else:
        arg1 = f"[{br1[0]}]" if bmode == "opt1" else rf"\label{{{br1[0]}}}"
        out.append(rf"\begin{{{env}}}{ws1}{arg1}")
        cur = br1[1]
    else:
      env, wmode = aliases.wrap_map[cmd]
      ws1, br1 = _arg(cur, 4000)
      if br1 is None:
        out.append(cmd)
      elif wmode == "body1":
        out.append(rf"\begin{{{env}}}{ws1}{br1[0]}\end{{{env}}}")
        cur = br1[1]
      elif (arg2 := _arg(br1[1], 4000))[1] is None:
        out.append(cmd)
      else:
        ws2, br2 = arg2[0], arg2[1]
        hdr = f"[{br1[0]}]" if wmode == "opt_body2" else rf"\label{{{br1[0]}}}"
        out.append(rf"\begin{{{env}}}{ws1}{hdr}{ws2}{br2[0]}\end{{{env}}}")
        cur = br2[1]
  out.append(text[cur:])
  return "".join(out)


def _collect_macro_def_spans(text: str) -> list[tuple[int, int]]:
  n = len(text)
  spans = [(m.start(), m.end()) for rx in (_NEWTHEOREM_RE, _DECLARETHEOREM_RE) for m in rx.finditer(text)]
  for mm in _MACRO_HEAD_RE.finditer(text):
    mp = _skip_ws(text, mm.end())
    while mp < n and text[mp] == "[" and (ob := _read_bracketed(text, mp, 200)) is not None:
      mp = _skip_ws(text, ob[1])
    if mm.group("cmd") in ("def", "gdef", "edef", "xdef"):
      if pm := re.match(r"(?:[^{}\n]{0,20}?#[1-9])*[^{}\n]{0,12}?(?=\{)", text[mp:]):
        mp += len(pm.group(0))
    if mp < n and (mb := _read_braced(text, mp, 2000)) is not None:
      spans.append((mm.start(), mb[1]))
  return spans


def _find_env_end(text: str, env_name: str, after_begin: int) -> tuple[int, int]:
  rx = re.compile(rf"\\(begin|end)\s*\{{\s*{re.escape(env_name)}\s*\}}")
  depth = 1
  for m in rx.finditer(text, after_begin):
    depth += 1 if m.group(1) == "begin" else -1
    if depth == 0:
      return m.start(), m.end()
  return len(text), len(text)


def _detect_adjacent_proof_span(text: str, starts: Sequence[int], after_end: int, seg_hi: int) -> str:
  tail = text[after_end : min(seg_hi, after_end + 160)]
  pf_s = pf_e = -1
  if (pm := _PROOF_BEGIN_RE.match(tail)) is not None:
    pf_s, pf_e = after_end + pm.start(1), _find_env_end(text, pm.group("penv"), after_end + pm.end())[1]
  elif (dm := _DEMO_BEGIN_RE.match(tail)) is not None:
    pf_s = after_end + dm.start(1)
    de = _DEMO_END_RE.search(text, after_end + dm.end(), seg_hi)
    pf_e = de.end() if de else after_end + dm.end()
  elif (ppm := _PLAIN_PROOF_BEGIN_RE.match(tail)) is not None:
    pf_s = after_end + ppm.start(1)
    if qm := _PLAIN_PROOF_END_RE.search(text, after_end + ppm.end(), min(seg_hi, pf_s + 8000)):
      pf_e = qm.end()
  if pf_e < 0:
    return ""
  l1, l2 = bisect_right(starts, pf_s), bisect_right(starts, min(pf_e - 1, len(text) - 1))
  return f"L{l1}-{l2}" if l2 > l1 else f"L{l1}"


def _resolve_figure_asset(source_dir: Path, cur_dir: Path, raw_asset: str) -> str:
  asset = raw_asset.strip()
  if not asset:
    return ""
  src = source_dir.resolve()
  suf = Path(asset).suffix.lower()

  def _fmt_sidecar(sc: Path, raw_cands: Sequence[Path]) -> str:
    sc_rel = sc.relative_to(src).as_posix()
    for rc in raw_cands:
      if _in_src(src, rc) and rc.is_file():
        return f"{sc_rel} (from {rc.relative_to(src).as_posix()})"
    return sc_rel

  for base in (cur_dir, source_dir):
    direct = (base / asset).resolve()
    if _in_src(src, direct) and suf in (".eps", ".ps"):
      for sc_name in dict.fromkeys((f"{direct.name}.png", f"{direct.stem}{suf}.png")):
        sc = (direct.parent / sc_name).resolve()
        if _in_src(src, sc) and sc.is_file():
          return _fmt_sidecar(sc, (direct,))
    if _in_src(src, direct) and direct.is_file():
      return direct.relative_to(src).as_posix()
    if not suf or (suf not in FIGURE_EXTS and not asset.lower().endswith((".eps.png", ".ps.png"))):
      for ext in FIGURE_EXTS:
        cand = (base / f"{asset}{ext}").resolve()
        if _in_src(src, cand) and cand.is_file():
          if ext in (".eps.png", ".ps.png"):
            rext = ext[:-4]
            return _fmt_sidecar(cand, ((base / f"{asset}{rext}").resolve(), (base / f"{asset}{rext.upper()}").resolve()))
          return cand.relative_to(src).as_posix()
  return f"{asset} [missing]"


def _extract_legacy_ps_assets(source_dir: Path, cur_dir: Path, block: str) -> list[tuple[int, int, str, str]]:
  found = [
      (gm.start(), gm.end(), res, lbl)
      for rx, lbl in _LEGACY_PS_RES
      for gm in rx.finditer(block)
      if (res := _resolve_figure_asset(source_dir, cur_dir, gm.group(1)))
  ]
  found.sort(key=lambda x: x[0])
  return found


def _extract_caption(block: str) -> str:
  if (m := re.search(r"\\caption\*?(?:\s*\[[^\]]*\])?\s*\{", block)) and (br := _read_braced(block, m.end() - 1, 1200)):
    return _clean_preview(br[0], 92)
  if am := _AMSTEX_CAPTION_RE.search(block):
    return _clean_preview(f"{am.group('head').strip()}: {am.group('body').strip()}".strip(": "), 92)
  return ""


def outline_paper(source_dir: Path, main_tex: Path, *, paper_label: str) -> dict[str, Any]:
  """Traverses the compiled TeX graph from `main_tex` and extracts the outline."""
  src_resolved, root_resolved = source_dir.resolve(), main_tex.resolve()
  root_dir = root_resolved.parent

  compiled_files: list[dict[str, Any]] = []
  compiled_paths: set[Path] = set()
  missing_inputs: list[str] = []
  custom_envs: dict[str, tuple[str, bool]] = {}
  aliases = _EnvAliases()
  seen_macros: set[str] = set()
  macros: list[dict[str, Any]] = []
  items: list[dict[str, Any]] = []
  figures: list[dict[str, Any]] = []
  doc_title = ""
  in_appendix = global_stop = False

  def _make_stmt(
      rel: str, text: str, starts: Sequence[int], s_off: int, after_end: int,
      seg_hi: int, kind: str, is_core: bool, title: str, body: str,
  ) -> dict[str, Any]:
    labels = _uniq([*_LABEL_RE.findall(body), *(_LABEL_RE.findall(title) if title else ())])
    refs = _uniq([
        rc for rm in _REF_RE.finditer(body) for rp in rm.group(1).split(",")
        if (rc := rp.strip()) and rc not in labels
    ])[:5]
    end_idx = max(s_off, min(after_end - 1, len(text) - 1))
    while end_idx > s_off and text[end_idx] in " \t\n":
      end_idx -= 1
    return {
        "item_type": "statement", "file": rel,
        "start_line": bisect_right(starts, s_off), "end_line": bisect_right(starts, end_idx),
        "kind": kind, "is_core": is_core,
        "title": _clean_preview(title, 64) if title else "",
        "labels": labels, "refs": refs, "preview": _clean_preview(body, 92),
        "proof_span": _detect_adjacent_proof_span(text, starts, after_end, seg_hi),
    }

  def _figure_block_assets(cur_dir: Path, block: str) -> tuple[list[str], bool]:
    assets = [ra for gm in _INCLUDEGRAPHICS_RE.finditer(block) if (ra := _resolve_figure_asset(src_resolved, cur_dir, gm.group(1)))]
    assets.extend(ps for _, _, ps, _ in _extract_legacy_ps_assets(src_resolved, cur_dir, block))
    for im in _INPUT_LINE_RE.finditer(block):
      cand_p, kind, raw_ref = _resolve_input_path(src_resolved, root_dir, cur_dir, im)
      if kind in ("diagram", "tex"):
        assets.append(cand_p.relative_to(src_resolved).as_posix() if cand_p else f"{raw_ref} [missing]")
    for rx, tag in (
        (r"\\begin\s*\{\s*picture\*?\s*\}|\\beginpicture\b", "[inline picture]"),
        (r"\\xymatrix(?![A-Za-z@])|\\begin\s*\{\s*xy\s*\}", "[inline xymatrix]"),
        (r"\\begin\s*\{\s*CD\s*\}|\\CD(?![A-Za-z@])", "[inline amscd CD]"),
    ):
      if re.search(rx, block):
        assets.append(tag)
    if _DIAGXY_BFIG_RE.search(block) or _DIAGXY_PRIM_RE.search(block):
      assets.append("[inline diagxy]")
    return _uniq(assets), bool(_TIKZ_ENV_RE.search(block))

  def _extract_segment(
      rel: str, cur_dir: Path, text: str, starts: Sequence[int],
      seg_lo: int, seg_hi: int, def_spans: Sequence[tuple[int, int]],
  ) -> None:
    nonlocal doc_title, in_appendix
    if seg_lo >= seg_hi:
      return

    if not doc_title:
      if (tm := _TITLE_HEAD_RE.search(text, seg_lo, seg_hi)) and (br := _read_braced(text, tm.end() - 1, 600)):
        doc_title = _clean_preview(re.sub(r"\\thanks\s*\{[^{}]*\}", "", br[0]).replace("\\\\", " "), 110)
      elif atm := _AMSTEX_TITLE_RE.search(text, seg_lo, seg_hi):
        doc_title = _clean_preview(atm.group("body").replace("\\\\", " "), 110)

    seg_items_i, seg_figs_i = len(items), len(figures)
    cov = [(a, b) for a, b in def_spans if a < seg_hi and b > seg_lo]
    fig_cov = list(cov)
    extra: list[dict[str, Any]] = []

    def _in(spans: Sequence[tuple[int, int]], p: int) -> bool:
      return any(a <= p < b for a, b in spans)

    def _def_pfx(p: int) -> bool:
      return bool(_MACRO_DEF_PREFIX_RE.search(text[max(seg_lo, p - 32) : p]))

    def _add_fig(
        s_off: int, e_off: int, assets: list[str], caption: str,
        labels: list[str] | None = None, tikz: bool = False,
    ) -> None:
      end_off = max(s_off, min(e_off - 1, len(text) - 1))
      figures.append({
          "file": rel, "start_line": bisect_right(starts, s_off), "end_line": bisect_right(starts, end_off),
          "assets": assets, "has_inline_tikz": tikz, "labels": labels or [], "caption": caption,
      })
      fig_cov.append((s_off, e_off))

    def _push(s_off: int, after_e: int, cov_e: int, kind: str, is_core: bool, title: str, body: str) -> None:
      extra.append(_make_stmt(rel, text, starts, s_off, after_e, seg_hi, kind, is_core, title, body))
      cov.append((s_off, cov_e))

    # 1. `\begin{env}...\end{env}` figures, inline diagrams, and theorem-like environments.
    pos = seg_lo
    while pos < seg_hi and (em := _ENV_BEGIN_RE.search(text, pos, seg_hi)) is not None:
      env, s_off = em.group("env"), em.start()
      if _in(cov, s_off):
        pos = em.end()
        continue
      if env in _FIGURE_ENVS:
        b_end, a_end = _find_env_end(text, env, em.end())
        blk = text[em.end() : min(b_end, seg_hi)]
        assets, tikz = _figure_block_assets(cur_dir, blk)
        _add_fig(s_off, a_end, assets, _extract_caption(blk), _uniq(_LABEL_RE.findall(blk)), tikz)
        cov.append((s_off, a_end))
        pos = max(em.end(), a_end)
        continue
      if env in _INLINE_DIAGRAM_META:
        b_end, a_end = _find_env_end(text, env, em.end())
        blk = text[em.end() : min(b_end, seg_hi)]
        tag, cap = _INLINE_DIAGRAM_META[env]
        lbls = _uniq(_LABEL_RE.findall(blk) + _LABEL_RE.findall(text[max(seg_lo, s_off - 80) : s_off]))[:2]
        _add_fig(s_off, a_end, [tag], cap or f"(amscd: {_clean_preview(blk, 60)})", lbls)
        pos = max(em.end(), a_end)
        continue

      classified, opt_title, b_start = None, "", em.end()
      if env in ("restatable", "restatable*"):
        p2 = _skip_ws(text, em.end())
        if ob := _read_bracketed(text, p2, 300):
          opt_title, p2 = ob[0], _skip_ws(text, ob[1])
        if b_env := _read_braced(text, p2, 80):
          inner = b_env[0].strip()
          classified = _classify_env(inner, custom_envs) or _classify_heading(inner, inner)
          b_mac = _read_braced(text, _skip_ws(text, b_env[1]), 80)
          b_start = b_mac[1] if b_mac else b_env[1]
      elif (classified := _classify_env(env, custom_envs)) is not None:
        if ob := _read_bracketed(text, _skip_ws(text, em.end()), 300):
          opt_title, b_start = ob

      if classified is None:
        pos = em.end()
        continue

      kind, is_core = classified
      b_end, a_end = _find_env_end(text, env, em.end())
      items.append(_make_stmt(rel, text, starts, s_off, a_end, seg_hi, kind, is_core, opt_title, text[b_start:b_end]))
      cov.append((s_off, a_end))
      for icd in _ENV_BEGIN_RE.finditer(text, b_start, min(b_end, seg_hi)):
        if (ienv := icd.group("env")) in _INLINE_DIAGRAM_META and not _in(fig_cov, icd.start()):
          ib_end, ia_end = _find_env_end(text, ienv, icd.end())
          lbls = _uniq(_LABEL_RE.findall(text[icd.end() : min(ib_end, seg_hi)]))[:2]
          _add_fig(icd.start(), ia_end, [_INLINE_DIAGRAM_META[ienv][0]], f"(in {kind} statement)", lbls)
      pos = max(em.end(), a_end)

    # 2. AMS-TeX / Plain-TeX `\proclaim`.
    for pm in _PROCLAIM_RE.finditer(text, seg_lo, seg_hi):
      if _in(cov, pm.start()) or _def_pfx(pm.start()):
        continue
      p_hd = _skip_ws(text, pm.end())
      if p_hd < seg_hi and text[p_hd] == "{":
        if (br := _read_braced(text, p_hd, 300)) is None:
          continue
        heading, body_s = br
      else:
        hd_end, pd, bd, i, lim = -1, 0, 0, p_hd, min(seg_hi, p_hd + 160)
        while i < lim and text[i : i + 2] != "\n\n":
          ch = text[i]
          if ch == "\\":
            i += 2
            continue
          if ch in "{}()":
            bd = max(0, bd + (1 if ch == "{" else -1 if ch == "}" else 0))
            pd = max(0, pd + (1 if ch == "(" else -1 if ch == ")" else 0))
          elif (
              ch == "." and not (pd or bd)
              and (i + 1 >= seg_hi or text[i + 1].isspace() or text[i + 1] == "~")
              and not _PROCLAIM_ABBREV_RE.search(text[p_hd:i])
          ):
            hd_end = i
            break
          i += 1
        if hd_end < 0:
          continue
        heading = " ".join(text[p_hd:hd_end].split())
        body_s = hd_end + 1 + (hd_end + 1 < seg_hi and (text[hd_end + 1].isspace() or text[hd_end + 1] == "~"))

      nxt = _PROCLAIM_RE.search(text, body_s, seg_hi)
      cap_i = nxt.start() if nxt else seg_hi
      if epm := _ENDPROCLAIM_RE.search(text, body_s, cap_i):
        body_e, after_e = epm.start(), epm.end()
      else:
        brm = _PLAIN_PARA_BREAK_RE.search(text, _skip_ws(text, body_s), cap_i)
        body_e = after_e = brm.start() if brm else cap_i
      _push(pm.start(), after_e, max(body_s, after_e), *_classify_heading(heading, "Theorem"), heading, text[body_s:body_e])

    # 3. AMS-TeX `\definition` / `\remark` / `\example` blocks.
    for bm in _AMSTEX_BLOCK_RE.finditer(text, seg_lo, seg_hi):
      if _in(cov, bm.start()) or _def_pfx(bm.start()):
        continue
      tag = bm.group("tag")
      if (br := _read_braced(text, bm.end() - 1, 260)) and (
          end_m := re.search(rf"\\end{tag}(?![A-Za-z@])", text[br[1] : min(seg_hi, br[1] + 6000)])
      ):
        abs_end = br[1] + end_m.end()
        _push(bm.start(), abs_end, abs_end, *_AMSTEX_BLOCK_KINDS[tag], br[0], text[br[1] : br[1] + end_m.start()])

    # 4. Command-style theorems (`\theorem`, `\lemma`, LaTeX-2.09 `\thm...\endthm`, custom cmds).
    cmd_table = {k: v for k, v in BUILTIN_CMD_THEOREMS.items() if k not in aliases.redefined_cmds}
    for c_env, c_val in custom_envs.items():
      c_clean = c_env.rstrip("*")
      if c_clean.isalpha() and c_clean not in {"def", "note", "section", "figure", "proof"}:
        cmd_table.setdefault(c_clean, c_val)
    cmd_table.update(aliases.cmd_theorems)
    if cmd_table:
      cmd_alt = "|".join(re.escape(k) for k in sorted(cmd_table, key=len, reverse=True))
      cmd_rx = re.compile(
          rf"(?m)^[ \t]*(?:\\(?:noindent|medskip|bigskip|smallskip|par)\b\s*)*\\(?P<cmd>{cmd_alt})(?![A-Za-z@])"
      )
      for cm in cmd_rx.finditer(text, seg_lo, seg_hi):
        if _in(cov, cm.start()):
          continue
        cname = cm.group("cmd")
        p_after = cm.end()
        while p_after < seg_hi and text[p_after] in " \t":
          p_after += 1
        if p_after < seg_hi and text[p_after] == "=":
          continue
        nxt = cmd_rx.search(text, cm.end(), seg_hi)
        pair_cap = min(nxt.start() if nxt else seg_hi, cm.end() + 6000)
        c_title, body_s, body_e, after_e = "", p_after, pair_cap, pair_cap

        if end_p := re.search(rf"\\end{re.escape(cname)}(?![A-Za-z@])", text[p_after:pair_cap]):
          body_e, after_e = p_after + end_p.start(), p_after + end_p.end()
          if ob := _read_bracketed(text, body_s, 240):
            c_title, body_s = ob
          elif (br1 := _read_braced(text, body_s, 120)) and len(br1[0].strip()) <= 64 and br1[1] < body_e:
            c_title, body_s = br1
        else:
          p_nw = _skip_ws(text, p_after)
          if p_nw < pair_cap and (ob := _read_bracketed(text, p_nw, 240)):
            c_title, p_nw = ob[0], _skip_ws(text, ob[1])
          if p_nw < pair_cap and text[p_nw] == "{":
            if (br1 := _read_braced(text, p_nw, 3000)) is None:
              continue
            p2 = _skip_ws(text, br1[1])
            body_s, body_e, after_e = p_nw + 1, br1[1] - 1, br1[1]
            if len(br1[0].strip()) <= 72 and p2 < pair_cap and "\n\n" not in text[br1[1] : p2] and (br2 := _read_braced(text, p2, 3000)):
              c_title, body_s, body_e, after_e = br1[0], p2 + 1, br2[1] - 1, br2[1]
            elif len(br1[0].strip()) <= 48 and "\n" not in br1[0]:
              brm = _PLAIN_PARA_BREAK_RE.search(text, br1[1], pair_cap)
              pe = brm.start() if brm else pair_cap
              if text[br1[1] : pe].strip() and not _PLAIN_PROOF_BEGIN_RE.match(text[br1[1] : pe]):
                c_title, body_s, body_e, after_e = br1[0], br1[1], pe, pe
          else:
            num_m = re.match(
                r"([0-9A-Z]+(?:\.[0-9A-Z]+)*(?:'|\*)?(?:\s*\([^)\n]{1,48}\))?)[.:]?(?=\s)",
                text[p_after:pair_cap],
            )
            if num_m and not c_title:
              c_title, body_s = num_m.group(1), p_after + num_m.end()
            else:
              body_s = p_after + (p_after < pair_cap and text[p_after] in ".:")
            ws_s = _skip_ws(text, body_s)
            brm = _PLAIN_PARA_BREAK_RE.search(text, ws_s, pair_cap)
            body_e = brm.start() if brm else pair_cap
            if pfm := re.search(r"(?m)^[ \t]*\\(?:Proof|proof|pf|biz|demo)(?![A-Za-z@])", text[ws_s:pair_cap]):
              body_e = min(body_e, ws_s + pfm.start())
            after_e = body_e

        if text[body_s:body_e].strip() or c_title.strip():
          _push(cm.start(), after_e, max(cm.end(), after_e), *cmd_table[cname], c_title, text[body_s:body_e])

    # 4b. Manual bold/smallcaps headers (`\noindent {\bf Lemma 1}.\quad {\sl ...}`).
    for ibm in _INLINE_BOLD_THM_RE.finditer(text, seg_lo, seg_hi):
      if _in(cov, ibm.start()):
        continue
      head_s = ibm.group("head").strip()
      kind, is_core = _classify_heading(head_s, "Theorem")
      p_bs, lim = _skip_ws(text, ibm.end()), min(seg_hi, ibm.end() + 6000)
      if re.match(r"\{\s*\\(?:sl|it|em)\b", text[p_bs:lim]) and (br_sl := _read_braced(text, p_bs, 4000)):
        _push(ibm.start(), br_sl[1], br_sl[1], kind, is_core, head_s, re.sub(r"^\s*\\(?:sl|it|em)\b\s*", "", br_sl[0]))
        continue
      brm = _PLAIN_PARA_BREAK_RE.search(text, p_bs, lim)
      stop_e = brm.start() if brm else lim
      if nxt_ib := _INLINE_BOLD_THM_RE.search(text, ibm.end(), stop_e):
        stop_e = nxt_ib.start()
      if text[p_bs:stop_e].strip():
        _push(ibm.start(), stop_e, max(ibm.end(), stop_e), kind, is_core, head_s, text[p_bs:stop_e])

    # 5. Section headings (LaTeX, harvmac, AMS-TeX, Plain-TeX).
    def _add_sec(off: int, kind: str, title: str, labels: list[str] | None = None) -> None:
      lno = bisect_right(starts, off)
      extra.append({
          "item_type": "section", "file": rel, "start_line": lno, "end_line": lno,
          "kind": kind, "is_core": True, "title": title, "labels": labels or [],
          "refs": [], "preview": "", "proof_span": "",
      })

    for am in _APPENDIX_RE.finditer(text, seg_lo, seg_hi):
      if not _in(cov, am.start()):
        in_appendix = True
        _add_sec(am.start(), "appendix", "Appendix")
    for sm in _SECTION_HEAD_RE.finditer(text, seg_lo, seg_hi):
      if not _in(cov, sm.start()) and (br := _read_braced(text, sm.end() - 1, 500)):
        lm = re.match(r"\s*\\label\s*\{\s*([^{}\s]+)\s*\}", text[br[1] : min(seg_hi, br[1] + 120)])
        lvl = {"newsec": "section", "subsec": "subsection"}.get(sm.group("lvl"), sm.group("lvl")) + sm.group("star")
        _add_sec(
            sm.start(), "appendix-section" if (in_appendix and lvl == "section") else lvl,
            _clean_preview(br[0], 84), _uniq(([lm.group(1)] if lm else []) + _LABEL_RE.findall(br[0])),
        )
    for hm in _AMSTEX_HEAD_RE.finditer(text, seg_lo, seg_hi):
      if not _in(cov, hm.start()):
        _add_sec(hm.start(), _AMSTEX_HEAD_LEVELS[hm.group("lvl")], _clean_preview(hm.group("body"), 84), _uniq(_LABEL_RE.findall(hm.group("body"))))
    for bsm in _PLAIN_BEGINSECTION_RE.finditer(text, seg_lo, seg_hi):
      if not _in(cov, bsm.start()):
        _add_sec(bsm.start(), "section", _clean_preview(bsm.group("title"), 84))

    if extra:
      items[seg_items_i:] = sorted(
          [*items[seg_items_i:], *extra], key=lambda x: (x["start_line"], x["item_type"] != "section")
      )

    # 6. Pre-2004 & standalone figures/diagrams.
    for ins_m in _AMSTEX_INSERT_RE.finditer(text, seg_lo, seg_hi):
      if not _in(fig_cov, ins_m.start()):
        blk = ins_m.group("body")
        assets, tikz = _figure_block_assets(cur_dir, blk)
        cap = _extract_caption(blk)
        if assets or tikz or cap:
          _add_fig(ins_m.start(), ins_m.end(), assets, cap or f"(AMS-TeX \\{ins_m.group('ins')})", _uniq(_LABEL_RE.findall(blk)), tikz)
    for rx, tag, cap_fn in (
        (_AMSTEX_CD_RE, "[inline amscd CD]", lambda b: f"(amscd: {_clean_preview(b, 60)})"),
        (_PICTEX_RE, "[inline picture]", lambda _: "(PiCTeX diagram)"),
        (_DIAGXY_BFIG_RE, "[inline diagxy]", lambda _: "(diagxy diagram)"),
    ):
      for dm in rx.finditer(text, seg_lo, seg_hi):
        if not _in(fig_cov, dm.start()):
          blk = dm.group("body")
          _add_fig(dm.start(), dm.end(), [tag], cap_fn(blk), _uniq(_LABEL_RE.findall(blk))[:2] if tag != "[inline picture]" else [])
    for xy_m in _XYMATRIX_RE.finditer(text, seg_lo, seg_hi):
      if not _in(fig_cov, xy_m.start()):
        br = _read_braced(text, xy_m.end() - 1, 4000)
        xy_end, blk = (br[1], br[0]) if br else (xy_m.end(), "")
        lbls = _uniq(_LABEL_RE.findall(blk) + _LABEL_RE.findall(text[max(seg_lo, xy_m.start() - 80) : xy_m.start()]))[:2]
        _add_fig(xy_m.start(), xy_end, ["[inline xymatrix]"], "(xy-pic \\xymatrix diagram)", lbls)

    dx_spans: list[tuple[int, int]] = []
    for dp_m in _DIAGXY_PRIM_RE.finditer(text, seg_lo, seg_hi):
      if not _in(fig_cov, dp_m.start()):
        dl = bisect_right(starts, dp_m.start())
        if dx_spans and dl <= dx_spans[-1][1] + 5:
          dx_spans[-1] = (dx_spans[-1][0], dl)
        else:
          dx_spans.append((dl, dl))
    for gs, ge in dx_spans:
      figures.append({
          "file": rel, "start_line": gs, "end_line": ge, "assets": ["[inline diagxy]"],
          "has_inline_tikz": False, "labels": [], "caption": "(diagxy diagram)",
      })

    for gm in _INCLUDEGRAPHICS_RE.finditer(text, seg_lo, seg_hi):
      if not _in(fig_cov, gm.start()) and (ra := _resolve_figure_asset(src_resolved, cur_dir, gm.group(1))):
        _add_fig(gm.start(), gm.end(), [ra], "(inline \\includegraphics)")
    for rel_s, rel_e, ps_asset, ps_cmd in _extract_legacy_ps_assets(src_resolved, cur_dir, text[seg_lo:seg_hi]):
      if not _in(fig_cov, seg_lo + rel_s):
        _add_fig(seg_lo + rel_s, seg_lo + rel_e, [ps_asset], f"(inline {ps_cmd})")

    if len(figures) > seg_figs_i + 1:
      figures[seg_figs_i:] = sorted(figures[seg_figs_i:], key=lambda fg: (fg["start_line"], fg["end_line"]))

  def _visit_file(tex_path: Path, stack: frozenset[Path], depth: int) -> None:
    nonlocal global_stop
    if global_stop or depth > MAX_INCLUDE_DEPTH or tex_path in stack:
      return
    try:
      raw_text = read_tex_file(tex_path)
    except OSError:
      return
    rel = tex_path.relative_to(src_resolved).as_posix()
    lines, end_doc_line, ignored_post, hit_end = scrub_compiled_lines(raw_text)
    compiled_files.append({
        "file": rel, "compiled_lines": len(lines), "total_lines": raw_text.count("\n") + 1,
        "end_document_line": end_doc_line, "ignored_post_end_lines": ignored_post,
    })
    compiled_paths.add(tex_path)

    raw_joined, raw_starts = _line_starts(lines)
    _extract_custom_theorems(raw_joined, custom_envs)
    _extract_macros(rel, raw_joined, raw_starts, seen_macros, macros, aliases)
    raw_defs = _collect_macro_def_spans(raw_joined)
    text = _expand_aliases_line_preserving(raw_joined, raw_defs, aliases)
    starts = _line_starts(text.split("\n"))[1] if text is not raw_joined else raw_starts
    def_spans = _collect_macro_def_spans(text) if text is not raw_joined else raw_defs

    skip_spans = [*def_spans, *((m.start(), m.end()) for m in _AMSTEX_INSERT_RE.finditer(text))]
    fpos = 0
    while fpos < len(text) and (fm := _ENV_BEGIN_RE.search(text, fpos)) is not None:
      if fm.group("env") in _FIGURE_ENVS:
        _, f_after = _find_env_end(text, fm.group("env"), fm.end())
        skip_spans.append((fm.start(), f_after))
        fpos = max(fm.end(), f_after)
      else:
        fpos = fm.end()

    cur_stack = stack | {tex_path}
    cursor = 0
    for im in _INPUT_LINE_RE.finditer(text):
      if any(a <= im.start() < b for a, b in skip_spans):
        continue
      target_p, kind, raw_ref = _resolve_input_path(src_resolved, root_dir, tex_path.parent, im)
      if kind == "skip":
        continue
      _extract_segment(rel, tex_path.parent, text, starts, cursor, im.start(), def_spans)
      cursor = im.end()
      if kind == "diagram":
        lno = bisect_right(starts, im.start())
        lbl = target_p.relative_to(src_resolved).as_posix() if target_p else f"{raw_ref} [missing]"
        figures.append({
            "file": rel, "start_line": lno, "end_line": lno, "assets": [lbl],
            "has_inline_tikz": False, "labels": [], "caption": "(included diagram source)",
        })
      elif kind == "missing":
        missing_inputs.append(f"{rel}:{bisect_right(starts, im.start())} -> {raw_ref}")
      elif target_p is not None:
        _visit_file(target_p, cur_stack, depth + 1)
        if global_stop:
          return

    _extract_segment(rel, tex_path.parent, text, starts, cursor, len(text), def_spans)
    if hit_end:
      global_stop = True

  _visit_file(root_resolved, frozenset(), 0)
  orphan_tex = [
      rp.relative_to(src_resolved).as_posix()
      for p in sorted(src_resolved.rglob("*.tex"))
      if p.is_file() and not p.name.startswith(".") and (rp := p.resolve()) not in compiled_paths
  ]
  stmts = [it for it in items if it["item_type"] == "statement"]
  counts = dict(Counter(str(it["kind"]) for it in stmts))
  core_total = sum(1 for it in stmts if it["is_core"])
  counter_summary = simulate_tex_counters(src_resolved, main_tex=root_resolved)
  return {
      "paper": paper_label,
      "source_dir": str(src_resolved),
      "main_tex": root_resolved.relative_to(src_resolved).as_posix(),
      "title": doc_title,
      "compiled_files": compiled_files,
      "orphan_tex_files": orphan_tex,
      "missing_inputs": missing_inputs,
      "counts": counts,
      "core_claims": core_total,
      "secondary_items": len(stmts) - core_total,
      "macros": macros,
      "items": items,
      "figures": figures,
      "compiled_counters": {
          "items": [dataclasses.asdict(ci) for ci in counter_summary.items],
          "equations": {
              lbl: {"number": num, "file": rel_f, "line": lno}
              for lbl, (num, rel_f, lno) in counter_summary.equations.items()
          },
          "label_to_number": dict(counter_summary.label_to_number),
      },
  }


_CTR_NEWTHEOREM_RE = re.compile(
    r"\\(?:sp)?newtheorem(\*?)\s*\{([A-Za-z@*]+)\}\s*(?:\[([A-Za-z@]+)\])?\s*\{([^{}\n]{1,80})\}\s*(?:\[([A-Za-z@]+)\])?"
)
_CTR_DECLARETHEOREM_RE = re.compile(
    r"\\declaretheorem(\*?)\s*(?:\[([^\]]*)\])?\s*\{([A-Za-z@*]+)\}"
)
_CTR_NUMBERWITHIN_RE = re.compile(
    r"\\(?:numberwithin|counterwithin)\s*\{([A-Za-z@]+)\}\s*\{([A-Za-z@]+)\}"
)
_CTR_THE_FMT_RE = re.compile(
    r"\\renewcommand\*?\s*\{\\the([A-Za-z@]+)\}\s*\{\\(Alph|alph|Roman|roman|arabic)\s*\{\1\}\}"
)
_CTR_THE_WITHIN_RE = re.compile(
    r"\\renewcommand\*?\s*\{\\the([A-Za-z@]+)\}\s*\{\\the(section|subsection|subsubsection)\s*\.\s*\\(?:arabic|Alph|alph|Roman|roman)\s*\{\1\}\}"
)
_CTR_INPUT_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^{}\s]+)\}")
_CTR_BEGIN_ENV_RE = re.compile(r"\\begin\{([A-Za-z@*]+)\}(?:\s*\[([^\]]*)\])?")
_CTR_RESTATABLE_RE = re.compile(r"\\begin\{restatable\*?\}(?:\s*\[([^\]]*)\])?\s*\{([A-Za-z@*]+)\}")
_CTR_SECTION_RE = re.compile(r"\\(section|subsection|subsubsection)(\*?)\s*(?:\[[^\]]*\])?\s*\{")
_CTR_SETCOUNTER_RE = re.compile(r"\\setcounter\{([A-Za-z@]+)\}\s*\{(-?\d+)\}")
_CTR_LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
_CTR_TAG_RE = re.compile(r"\\tag\*?\{([^}]+)\}")
_CTR_STANDARD_MATH_ENVS: dict[str, str] = {
    "theorem": "Theorem", "thm": "Theorem", "lemma": "Lemma", "lem": "Lemma",
    "proposition": "Proposition", "prop": "Proposition", "corollary": "Corollary", "cor": "Corollary",
    "definition": "Definition", "defn": "Definition", "conjecture": "Conjecture", "conj": "Conjecture",
    "claim": "Claim", "example": "Example", "remark": "Remark", "rem": "Remark", "assumption": "Assumption",
}
_CTR_EQ_ENVS = frozenset({"equation", "align", "gather", "multline", "eqnarray", "flalign"})
_CTR_ROMAN_PAIRS = (
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
    (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
)


@dataclasses.dataclass
class _CtrEnvSpec:
  env: str
  title: str
  counter: str
  numbered: bool


@dataclasses.dataclass
class TexCounterItem:
  kind: str
  env: str
  compiled_number: str
  label: str | None
  opt_title: str | None
  file: str
  line: int


@dataclasses.dataclass
class TexCounterSummary:
  entrypoint: str = ""
  file_line_counts: dict[str, int] = dataclasses.field(default_factory=dict)
  items: list[TexCounterItem] = dataclasses.field(default_factory=list)
  equations: dict[str, tuple[str, str, int]] = dataclasses.field(default_factory=dict)
  label_to_number: dict[str, str] = dataclasses.field(default_factory=dict)


def _ctr_int_to_alpha(n: int, *, upper: bool = True) -> str:
  if n <= 0:
    return str(n)
  base = ord("A") if upper else ord("a")
  out: list[str] = []
  while n > 0:
    n, rem = divmod(n - 1, 26)
    out.append(chr(base + rem))
  return "".join(reversed(out))


def _ctr_int_to_roman(n: int) -> str:
  if n <= 0:
    return str(n)
  out: list[str] = []
  for val, sym in _CTR_ROMAN_PAIRS:
    q, n = divmod(n, val)
    out.append(sym * q)
  return "".join(out)


def simulate_tex_counters(source_dir: Path, *, main_tex: Path | None = None) -> TexCounterSummary:
  """Simulates compiled LaTeX theorem/section/equation counters across `source_dir`."""
  summary = TexCounterSummary()
  if not source_dir.is_dir():
    return summary
  src_resolved = source_dir.resolve()
  tex_files = sorted(
      p for p in src_resolved.rglob("*.tex")
      if p.is_file() and not any(pt.startswith(".") for pt in p.relative_to(src_resolved).parts)
  )
  if not tex_files:
    return summary

  clean_map: dict[Path, tuple[list[str], bool]] = {}
  for tf in tex_files:
    try:
      raw = read_tex_file(tf)
    except OSError:
      continue
    scrubbed, _, _, hit_end = scrub_compiled_lines(raw)
    clean_map[tf] = (scrubbed, hit_end)
    summary.file_line_counts[tf.relative_to(src_resolved).as_posix()] = len(raw.splitlines())
  if not clean_map:
    return summary

  if main_tex is not None and main_tex.resolve() in clean_map:
    root_tex = main_tex.resolve()
  else:
    joined_map = {tf: "\n".join(lines) for tf, (lines, _) in clean_map.items()}
    cands = (
        [tf for tf, txt in joined_map.items() if "\\documentclass" in txt and "\\begin{document}" in txt]
        or [tf for tf, txt in joined_map.items() if "\\begin{document}" in txt]
        or list(clean_map)
    )
    root_tex = max(cands, key=lambda p: (p.name == "main.tex", len(joined_map[p])))
  summary.entrypoint = root_tex.relative_to(src_resolved).as_posix()

  stream: list[tuple[str, int, str]] = []
  visited: set[Path] = set()
  stopped = False

  def _append(fpath: Path) -> None:
    nonlocal stopped
    if stopped or (rp := fpath.resolve()) in visited or rp not in clean_map:
      return
    visited.add(rp)
    rel = rp.relative_to(src_resolved).as_posix()
    lines, hit_end = clean_map[rp]
    for lno, ln in enumerate(lines, 1):
      if stopped:
        return
      if m_in := _CTR_INPUT_RE.search(ln):
        inc = rp.parent / m_in.group(1).strip()
        inc = (inc if inc.suffix else inc.with_suffix(".tex")).resolve()
        if inc in clean_map:
          _append(inc)
          continue
      stream.append((rel, lno, ln))
    if hit_end:
      stopped = True

  _append(root_tex)
  styles = [
      read_tex_file(p)
      for ext in ("*.sty", "*.cls")
      for p in sorted(src_resolved.rglob(ext))
      if p.is_file() and not any(pt.startswith(".") for pt in p.relative_to(src_resolved).parts)
  ]
  preamble = "\n".join([*styles, *(ln for _, _, ln in stream)])
  is_revtex = bool(re.search(r"\\documentclass[^\{]*\{revtex", preamble, re.I))
  env_specs: dict[str, _CtrEnvSpec] = {}
  counter_within: dict[str, str] = {}

  for m in _CTR_NEWTHEOREM_RE.finditer(preamble):
    star, env, shared, title, within = m.groups()
    numbered = star != "*" and not env.endswith("*")
    base = env.rstrip("*")
    cnt = shared if (shared and numbered) else base
    clean_t = re.sub(r"\\[A-Za-z]+\s*", "", title).strip() or _CTR_STANDARD_MATH_ENVS.get(base.lower(), base.capitalize())
    env_specs[env] = _CtrEnvSpec(env, clean_t, cnt, numbered)
    if within and numbered:
      counter_within[cnt] = within

  for m in _CTR_DECLARETHEOREM_RE.finditer(preamble):
    star, opts_raw, env = m.groups()
    opts = opts_raw or ""
    numbered = star != "*" and "numbered=no" not in opts.replace(" ", "")
    m_name = re.search(r"name\s*=\s*\{?([^,\}\]]+)\}?", opts)
    title = m_name.group(1).strip() if m_name else _CTR_STANDARD_MATH_ENVS.get(env.lower(), env.capitalize())
    m_sib = re.search(r"(?:sibling|numberlike)\s*=\s*([A-Za-z@]+)", opts)
    m_win = re.search(r"(?:numberwithin|within|parent)\s*=\s*([A-Za-z@]+)", opts)
    cnt = m_sib.group(1) if (m_sib and numbered) else env
    win = m_win.group(1) if (m_win and numbered) else None
    env_specs[env] = _CtrEnvSpec(env, title, cnt, numbered)
    if win:
      counter_within[cnt] = win

  for m in _CTR_NUMBERWITHIN_RE.finditer(preamble):
    counter_within[m.group(1)] = m.group(2)
  for m in _CTR_THE_WITHIN_RE.finditer(preamble):
    counter_within.setdefault(m.group(1), m.group(2))
  counter_fmt = {m.group(1): m.group(2) for m in _CTR_THE_FMT_RE.finditer(preamble)}

  counters: dict[str, int] = {"section": 0, "subsection": 0, "subsubsection": 0, "equation": 0}
  in_doc = not any("\\begin{document}" in ln for _, _, ln in stream)
  in_appendix = in_subeq = False
  parent_eq, subeq_idx = "", 0

  def _reset(parent: str) -> None:
    if parent == "section":
      counters["subsection"] = counters["subsubsection"] = 0
    elif parent == "subsection":
      counters["subsubsection"] = 0
    for cnt, win in counter_within.items():
      if win == parent:
        counters[cnt] = 0

  def _fmt(cnt: str) -> str:
    val = counters.get(cnt, 0)
    if cnt == "section" and (in_appendix or is_revtex):
      return _ctr_int_to_alpha(val) if in_appendix else _ctr_int_to_roman(val)
    if cnt == "subsection" and is_revtex:
      return f"{_fmt('section')}.{_ctr_int_to_alpha(val)}"
    fmt = counter_fmt.get(cnt)
    if fmt in ("Alph", "alph"):
      return _ctr_int_to_alpha(val, upper=(fmt == "Alph"))
    if fmt in ("Roman", "roman"):
      return _ctr_int_to_roman(val) if fmt == "Roman" else _ctr_int_to_roman(val).lower()
    win = counter_within.get(cnt)
    return f"{_fmt(win)}.{val}" if win in ("section", "subsection", "subsubsection") else str(val)

  idx, n_stream = 0, len(stream)
  while idx < n_stream:
    rel_f, line_no, ln = stream[idx]
    if not in_doc:
      if "\\begin{document}" in ln:
        in_doc = True
        ln = ln.split("\\begin{document}", 1)[1]
        if not ln.strip():
          idx += 1
          continue
      else:
        idx += 1
        continue
    if re.search(r"\\appendix\b|\\begin\{appendices\}", ln):
      in_appendix, counters["section"] = True, 0
      _reset("section")
    for m_sc in _CTR_SETCOUNTER_RE.finditer(ln):
      counters[m_sc.group(1)] = int(m_sc.group(2))
    if (m_sec := _CTR_SECTION_RE.search(ln)) and m_sec.group(2) != "*" and not _MACRO_DEF_PREFIX_RE.search(ln[: m_sec.start()]):
      lvl = m_sec.group(1)
      counters[lvl] = counters.get(lvl, 0) + 1
      _reset(lvl)
    if "\\begin{subequations}" in ln:
      counters["equation"] = counters.get("equation", 0) + 1
      parent_eq, in_subeq, subeq_idx = _fmt("equation"), True, 0
    elif "\\end{subequations}" in ln:
      in_subeq = False

    if m_beg := _CTR_BEGIN_ENV_RE.search(ln):
      env_name, opt_title = m_beg.group(1), m_beg.group(2)
      end_tok = f"\\end{{{env_name}}}"
      if env_name in ("restatable", "restatable*") and (m_rs := _CTR_RESTATABLE_RE.search(ln)):
        opt_title, env_name = m_rs.group(1), m_rs.group(2)
      base_low = env_name.rstrip("*").lower()
      spec = env_specs.get(env_name) or (
          _CtrEnvSpec(env_name, _CTR_STANDARD_MATH_ENVS[base_low], base_low, not env_name.endswith("*"))
          if base_low in _CTR_STANDARD_MATH_ENVS else None
      )
      if spec is not None:
        body, j = [ln], idx + 1
        if end_tok not in ln:
          while j < n_stream and end_tok not in stream[j][2]:
            if len(body) < 25:
              body.append(stream[j][2])
            j += 1
          if j < n_stream and len(body) < 25:
            body.append(stream[j][2])
        blob = " ".join(x.strip() for x in body)
        lbl = m_lbl.group(1).strip() if (m_lbl := _CTR_LABEL_RE.search(blob)) else None
        if spec.numbered:
          counters[spec.counter] = counters.get(spec.counter, 0) + 1
          comp_num = f"{spec.title} {_fmt(spec.counter)}"
          if lbl:
            summary.label_to_number[lbl] = comp_num
        else:
          comp_num = f"{spec.title} (unnumbered)"
        summary.items.append(TexCounterItem(
            spec.title, env_name, comp_num, lbl, opt_title.strip() if opt_title else None, rel_f, line_no
        ))
        idx += 1
        continue

      if base_low in _CTR_EQ_ENVS and not env_name.endswith("*"):
        eq_lines, j = [ln], idx
        while end_tok not in eq_lines[-1] and j + 1 < n_stream:
          j += 1
          eq_lines.append(stream[j][2])
        eq_blob = "\n".join(eq_lines)
        for r_txt in (re.split(r"\\\\", eq_blob) if base_low != "equation" else [eq_blob]):
          if "\\nonumber" in r_txt or "\\notag" in r_txt:
            continue
          if m_tag := _CTR_TAG_RE.search(r_txt):
            eq_num = f"({m_tag.group(1).strip()})"
          elif in_subeq:
            subeq_idx += 1
            eq_num = f"({parent_eq}{_ctr_int_to_alpha(subeq_idx, upper=False)})"
          else:
            counters["equation"] = counters.get("equation", 0) + 1
            eq_num = f"({_fmt('equation')})"
          for m_l in _CTR_LABEL_RE.finditer(r_txt):
            k = m_l.group(1).strip()
            summary.equations[k] = (eq_num, rel_f, line_no)
            summary.label_to_number[k] = f"Eq. {eq_num}"
        idx = min(j + 1, n_stream)
        continue
    idx += 1
  return summary


def _format_item_line(it: dict[str, Any]) -> str:
  f, l1, l2, lbls = it["file"], int(it["start_line"]), int(it["end_line"]), it["labels"]
  if it["item_type"] == "section":
    kind = str(it["kind"])
    indent = "" if kind in _TOP_LEVEL_SECTION_KINDS else ("    " if kind.startswith("subsubsection") else "  ")
    return f"{indent}[{kind}] {f}:{l1} — {it['title']}" + (f" [label={','.join(lbls)}]" if lbls else "")
  span = f"{l1}-{l2}" if l2 > l1 else f"{l1}"
  title = f" ({it['title']})" if it["title"] else ""
  lbl_s = f" \\label{{{','.join(lbls)}}}" if lbls else ""
  pf = f" [proof {it['proof_span']}]" if it["proof_span"] else ""
  ref_s = f" [refs: {','.join(it['refs'])}]" if it["refs"] else ""
  prev = f": {it['preview']}" if it["preview"] else ""
  return f"  - {it['kind']}{title} @ {f}:{span}{lbl_s}{pf}{ref_s}{prev}"


def render_outline_text(data: dict[str, Any]) -> str:
  """Renders the compiled TeX outline as compact Markdown."""
  compiled_files, counts = data["compiled_files"], data["counts"]
  macros, items, figures = data["macros"], data["items"], data["figures"]
  total_lines = sum(int(cf["compiled_lines"]) for cf in compiled_files)
  out = [
      f"# TeX Outline: {data['paper']} (main: {data['main_tex']}, "
      f"{len(compiled_files)} compiled file(s), {total_lines} compiled lines)"
  ]
  if data["title"]:
    out.append(f"Title: {data['title']}")

  file_parts: list[str] = []
  for cf in compiled_files:
    note = ""
    if cf["end_document_line"] is not None:
      ign = int(cf["ignored_post_end_lines"])
      note = f", \\end{{document}}@L{cf['end_document_line']}" + (f", ignored {ign} post-end lines" if ign > 0 else "")
    file_parts.append(f"{cf['file']} ({cf['compiled_lines']}L{note})")
  out.append("Compiled order: " + " -> ".join(file_parts))

  if orphans := data["orphan_tex_files"]:
    extra = f" (+{len(orphans) - 8} more)" if len(orphans) > 8 else ""
    out.append(f"Uncompiled orphan .tex (IGNORE): {', '.join(orphans[:8])}{extra}")
  if missing := data["missing_inputs"]:
    out.append("Missing \\input targets: " + "; ".join(missing[:6]))
  if counts:
    ordered = sorted(counts.items(), key=lambda kv: (kv[0] not in _CORE_INVENTORY_KINDS, kv[0]))
    cnt_s = ", ".join(f"{v} {k}" for k, v in ordered)
    out.append(
        f"Inventory: {data['core_claims']} core item(s) + "
        f"{data['secondary_items']} remark/example/notation item(s) ({cnt_s})"
    )
  else:
    out.append(
        "Inventory: 0 theorem-like environments detected "
        "(check prose claims / suitability gate before formalizing)."
    )

  if macros:
    out.append(f"## Macros & Operators ({len(macros)}/{len(macros)})")
    out.extend(f"  {mc['name']}{mc['arity']} := {mc['body']}  ({mc['file']}:{mc['line']})" for mc in macros)

  out.append(f"## Sections & Statements ({len(items)} shown)")
  out.extend([_format_item_line(it) for it in items] or ["  (none)"])

  if figures:
    out.append(f"## Figures & Diagrams ({len(figures)}/{len(figures)})")
    for fg in figures:
      l1, l2 = int(fg["start_line"]), int(fg["end_line"])
      span = f"{l1}-{l2}" if l2 > l1 else f"{l1}"
      parts = [*fg["assets"], *(["[inline tikz]"] if fg["has_inline_tikz"] else [])]
      lbl_s = f" \\label{{{','.join(fg['labels'])}}}" if fg["labels"] else ""
      cap_s = f" — {fg['caption']}" if fg["caption"] else ""
      out.append(f"  - {fg['file']}:{span}{lbl_s} files=[{', '.join(parts) or '[no file]'}]{cap_s}")

  cc = data.get("compiled_counters") or {}
  cc_items = cc.get("items") or []
  cc_eqs = cc.get("equations") or {}
  if cc_items or cc_eqs:
    out.append(f"## Compiled TeX Counters ({len(cc_items)} statement(s), {len(cc_eqs)} labeled eq(s))")
    for ci in cc_items[:120]:
      lbl_s = f" [`{ci['label']}`]" if ci.get("label") else ""
      out.append(f"  - {ci['compiled_number']}{lbl_s} @ {ci['file']}:{ci['line']}")
    if len(cc_items) > 120:
      out.append(f"  - ... ({len(cc_items) - 120} more statement counters; use `--json` for full list)")
    if cc_eqs:
      eq_parts = [f"Eq. {info['number']} (`{lbl}` @ {info['file']}:{info['line']})" for lbl, info in list(cc_eqs.items())[:40]]
      out.append("  - Equations: " + "; ".join(eq_parts) + (f" (+{len(cc_eqs) - 40} more)" if len(cc_eqs) > 40 else ""))
  return "\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("target", nargs="?", default="",
                  help="Source directory (default: `.source/`), work directory, main `.tex` path, or paper slug.")
  ap.add_argument("--repo-root", type=Path, default=None,
                  help="Work package or repository root (default: cwd if `.source/` exists, else repo root).")
  ap.add_argument("--out", default="", metavar="PATH", help="Also write the outline to PATH (e.g. `.lake/tex_map.md`).")
  ap.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
  args = ap.parse_args(argv)

  repo_root = (
      args.repo_root.resolve() if args.repo_root is not None
      else Path.cwd().resolve() if (Path.cwd() / ".source").is_dir()
      else Path(__file__).resolve().parent.parent
  )
  try:
    source_dir, explicit_main, label = resolve_target(args.target, repo_root)
  except FileNotFoundError as exc:
    print(f"tex_outline: {exc}", file=sys.stderr)
    return 1

  main_tex = explicit_main or detect_main_tex(source_dir)
  if main_tex is None:
    intake = sorted(
        p.relative_to(source_dir).as_posix()
        for p in source_dir.iterdir()
        if p.is_file() and not p.name.startswith(".")
    )
    if args.json:
      print(json.dumps({"paper": label, "source_dir": str(source_dir), "main_tex": None, "intake_files": intake}, indent=2))
    else:
      print(f"# TeX Outline: {label} — no `.tex` files in {source_dir} (files: {', '.join(intake[:12]) or 'none'})")
    return 0

  data = outline_paper(source_dir, main_tex, paper_label=label)
  rendered = "" if args.json and not args.out else render_outline_text(data)
  if args.out:
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
  sys.stdout.write(json.dumps(data, indent=2) + "\n" if args.json else rendered)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
