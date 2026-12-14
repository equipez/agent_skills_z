# 项目操作

下面用 fish 表示命令。`$skill` 是实际 `SKILL.md` 所在目录，`$tex` 是主文件，`$project` 是独立的 Lean 项目目录。三者使用绝对路径。命令只在任务要求的阶段运行。检查每一步退出码。执行构建前核对现有项目的 Lake 配置及来源，Lean 和 Lake 能运行项目代码。

## 梳理和初始化

```fish
python3 -I -B "$skill/scripts/prepare.py" "$tex"
```

内置双文件练习在 `$skill/assets/example/main.tex`。对真实论文，先核对 `missing_inputs`、`orphan_tex_files` 和实际参与编译的文件。主文件目录之外的引用、复杂宏、分散的证明可能需要人工定位。`refs` 及 `proof_refs_hint` 仅作提示。缺失输入会产生非零退出码。索引中的文件哈希覆盖识别到的 TeX 文件和目录树中常规的 `.sty`、`.cls` 文件，不涵盖所有外部依赖。

新项目默认使用启动目录下的 `lean/`。在任何 `cd` 之前记录 `set project "$PWD/lean"`。如果已在用户指定的项目目录内，直接设 `set project "$PWD"`。允许在 TeX 主文件旁创建项目子目录。递归搜寻 TeX、样式和文档类文件时，扫描器跳过 `.lake/` 以及同时包含 `lean-toolchain` 与 Lake 配置的子项目。显式引用的 TeX 文件仍会按原文追踪。

只在项目目录不存在或为空且允许写入时初始化。已有项目直接复用，遇到同名的其他目录先确认用途。省略 `--init` 或 `--compare` 后面的项目路径时，脚本使用调用目录下的 `lean/`。

```fish
python3 -I -B "$skill/scripts/prepare.py" "$tex" --init "$project"
```

脚本创建 `lean-toolchain`、`lakefile.toml`、`tex_map.json`、`verify.fish` 和空目录 `MyPaper/`。已有项目跳过初始化。只在尚无锁文件的新项目中执行首次依赖解析，已有锁文件时保留固定版本。新项目使用 Lean 和 mathlib v4.36.0。若用户用 elan 链接了别名，核对该项目选择的工具链，避免改全局默认版本。

```fish
cd "$project"
and lean --version
and lake --version
and env MATHLIB_NO_CACHE_ON_UPDATE=1 lake --keep-toolchain update
and env RAYON_NUM_THREADS=4 lake exe cache get Mathlib.Basic.Real.Basic Mathlib.Tactic.Linarith
```

缓存参数按实际导入调整。可在 `.lake/packages/mathlib/Mathlib/` 搜索候选引理，用项目环境中的 `#check` 核实类型、隐式参数和前提。若使用 PaperLib 等额外库，先核对 Lean 版本和依赖，检查目标的传递公理，包括依赖私有公理的 `megatheorem`。无需将未使用的库加入项目。

## 选择验证范围

默认允许部分验证。在 `mapping.json` 中记录已完成的对应关系，逐项检查用户指定的目标。缺少映射的算法或命题会列为 `UNVERIFIED`，不会单独阻止打包。项目中所有可审计的手写定理仍须通过。两种模式都要求至少有一个论文条目对应已证明的 Lean 定理。

若用户要求验证全部目标，给每条 `verify.py` 验证、同步、刷新和打包命令加上 `--strict`。例如在核对改稿后执行

```fish
python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex" --refresh --strict
and python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex" --package --strict
```

严格模式要求扫描结果中至少有一个目标。范围包括 Algorithm、Lemma、Theorem、Proposition、Corollary、Claim、Fact、Observation 和 Property。算法须有定义或结构体，命题须有已证明的定理。Remark、Example、Conjecture、Definition 和 Assumption 不单独要求证明。任一目标缺少映射或编号不可解析时，脚本报告原文位置和标签，以非零状态停止。可用当前 `.aux` 或脚本识别的模拟编号，须对照排版稿复查编号和覆盖范围。

终端和包内 `verification-report.txt` 会记录模式、论文目标计数和严格检查结果。论文目标按扫描到的条目计数，清单中一条命题可能对应多个证明。只有扫描到的目标受上述检查约束，仍要对照原文检查漏识别的环境和数学含义。审计预览和单独写入审计文件不接受 `--strict`。

## 从声明生成审计

按论文建模块，保留独立分支，让 `MyPaper.lean` 导入每个分支。将可审计结论写成 `MyPaper` 名下显式命名的公开 `theorem` 或 `lemma`。支持普通名称、字母、下划线和末尾撇号。私有定理、特殊标识符和无法分类的声明会要求人工处理。不要把未导入的草稿混在 `MyPaper/` 里。先用 `lake build MyPaper.Algorithm` 等命令逐步解决证明问题。

**手写输入。** 在项目根目录维护 `mapping.json`，键取 `tex_map.json` 中陈述的 TeX 标签，无标签时用 `文件名:起始行号`。值是对应声明的全名或名称数组。一个陈述内有多个标签时用首个标签。以下是内置练习的示例。

```json
{
  "alg:step": ["MyPaper.step", "MyPaper.IsRun"],
  "lem:dec": "MyPaper.strict_decrease",
  "thm:success": "MyPaper.success_strict"
}
```

只选择论文中实际形式化的目标，说明未映射陈述是否在用户要求的范围内。证明中新增的辅助引理即使没有论文标签也会自动审计。无需在映射里填写编号、依赖或文件路径。手写的假设解释、库引理和未解决的问题放在 `Correspondence.md` 的自动生成区之外或 `FormalizationNotes.md`。

将每个算法标签映射到描述算法的公开定义或结构体，例如上面的 `step` 和 `IsRun`。算法相关定理另按论文命题映射。没有可用的 `.aux` 时，脚本可模拟常见的 `\usepackage{algorithm}` 连续编号和 `\usepackage[section]{algorithm}` 按节编号。请用排版稿核对模拟编号，特别留意自定义计数器。编号核对失败时检查源码注释和手写说明，再重新同步。

**生成与复查。** 先比较原稿快照。首次生成或只更新 Lean 和映射时运行 `--sync`。复查时去掉 `--sync`，脚本会比较现有文件并报告差异。所有命令均可用绝对路径从任意目录运行。

```fish
python3 -I -B "$skill/scripts/prepare.py" "$tex" --compare "$project"
and python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex" --sync
and python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex"
```

1. `verify.py` 调用 `lake build`，再把 `inspect.lean` 交给项目中的 Lean 运行。检查器通过模块、声明类型和源码位置区分手写定理、结构体字段和编译器辅助声明，收集签名、传递公理及证明项中的常量。脚本将磁盘模块和入口导入的模块逐个比对。
2. `reconcile.py` 通过 `mapping.json` 连接论文与 Lean。优先只读主文件同名且不早于已跟踪源码的 `.aux` 中可识别的 `\newlabel`，也可用 `--aux "/path/to/main.aux"` 指定。其余编号来源标为 `simulated` 或 `unresolved`。时间戳只能筛除明显过期的文件，遇到复杂宏、分卷和未解析项仍需核对实际排版。脚本不执行 TeX。支持 `Theorem 3.1 (thm:success)`、`thm:success (Theorem 3.1)` 及模板中用反引号包围标签的写法，也检查 `Assumptions 2.1–2.4` 的末项是否存在。孤立的编号无法推断所指。优先在证明源码注释中引用标签，统一在生成的 `Audit.lean` 中显示编号。
3. `--sync` 自动生成 `declarations.txt`、`sources.txt` 和 `Audit.lean`，更新 `dependencies.json`、`Correspondence.md` 与 `DependencyGraph.md`。Markdown 仅管理 `lean-formalize:generated` 标记之间的段落。已有自定义审计、已删除的审计目标、冲突文件或不匹配的快照需先复查，禁止直接覆盖。旧版项目可补上 `mapping.json` 后执行 `--sync`。不带映射的旧项目普通检查仅核对清单与证明，含 TeX 快照的项目打包前须完成映射。
4. `dependencies.json` 的 `theorems` 按全名索引。`direct` 是证明项实际直接引用的项目手写定理，`transitive` 是沿这些边可达的全部定理，`used_by` 和 `affected` 分别给出直接和递归下游。`type_refs` 另列签名中的本地引用。自动生成的辅助项和库内部步骤不在这张图中。`paper` 对照证明中的引用提示和已映射的 Lean 直接引用。`Review` 说明可能有另一条证明路线或引用不全，逐项解释差异。`Unmapped` 表示尚未建立对应，不能据此宣称整篇验证完毕。
5. `Audit.lean` 通过 `#check`、`#print axioms` 和 `Lean.collectAxioms` 核对全部目标，只允许 `propext`、`Classical.choice`、`Quot.sound`。人工核对原文与签名时也要展开结构体和定义中的前提。`--show-audit` 可单独预览清单对应的审计文本，`--write-audit` 仅用于按已有清单新建审计。两者均不执行完整验证。

## 复查和补充材料

TeX 更新后先用 `prepare.py --compare` 找出变化。检测到改稿时比较命令以非零状态退出。读旧快照、`dependencies.json` 中的 `affected` 和新 `--json` 输出，结合算法、定义和实际引用逐项复查。修正受影响的 Lean 文件和映射，核对新版陈述后单独运行下面的命令。

```fish
python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex" --refresh
```

`--refresh` 包含同步和公理审计，成功后才替换 `tex_map.json`。检查差异和未映射项。普通检查、`--sync` 和单独打包均拒绝使用与原稿不匹配的快照。不要将 `prepare.py --json` 直接重定向到旧快照。

只有用户需要补充材料时才打包。使用已获取依赖、允许启动 bubblewrap 的 Linux 环境。

```fish
python3 -I -B "$skill/scripts/prepare.py" "$tex" --compare "$project"
and python3 -I -B "$skill/scripts/verify.py" "$project" --tex "$tex" --package
```

`--package` 在项目内临时目录复用已下载的依赖，重新构建，重复核对清单、编号、依赖和公理，再运行 `lake env leanexport MyPaper -- ...` 与 `lake check --from-export=...`。清单或生成区过期会停止打包。成功后直接生成 `$project/MyPaper-supplement.tar.gz`。同名文件存在时依次使用 `-2`、`-3` 等后缀，以实际 `Archive:` 路径为准。仍可用 `--package "$release"` 指定尚不存在的独立输出目录。

包内的 `verification-summary.txt` 是等宽纯文本清单，首行为标题，列表前后各有一行 `===================`。五列依次为论文条目、Lean 源文件、Lean 声明、检查状态和实际依赖的传递公理。只在成功打包时生成，随包纳入 `SHA256SUMS`。

- `PASS` 表示对应定理已经编译、通过公理审计、在导出文件中找到相应的定理声明且通过内核回放。一条命题拆成多个定理时分行列出。末尾的 `Lean only` 列出未单独对应论文命题的辅助证明。
- `CHECKED` 表示算法定义或结构体通过编译、公理检查、导出核对和回放。每个算法占一行，合并列出文件、声明和公理并集。算法的数学性质需由相应定理证明。
- `UNVERIFIED` 表示扫描到的算法或命题没有映射。缺失数据用 `-` 表示，未解析的编号用 `(?)` 标记。公理列的 `none` 表示该声明没有公理依赖。公理列不包含定理自身的数学假设。

包内还保留审核所需源码、配置、清单、`Audit.lean`、导出证明、详细记录 `verification-report.txt`、说明和 SHA256 校验值。论文、索引、映射、依赖图、内部笔记和 `.lake/` 留在本地。检查身份信息，解压到新目录按 `README.txt` 复核。不要自动发送或发布。

## 项目内的 verify.fish

新项目自动获得此脚本。对授权维护的同模板旧项目，可用 `cp -n "$skill/assets/project/verify.fish" "$project/verify.fish"` 补入。已有同名脚本时先核实内容。脚本只供作者使用，未收入验证包。脚本默认调用 `$HOME/.codex/skills/lean-formalize/scripts/verify.py`，也支持 `$CODEX_HOME/skills/lean-formalize`。可用环境变量 `LEAN_FORMALIZE_HOME` 指定技能根目录。

脚本从自身所在目录定位项目，默认在项目父目录查找 `tex_map.json` 记录的主文件。可从任意目录运行 `fish "$project/verify.fish" --tex "$tex" --sync`。可选的 `--tex` 和 `--aux` 接受绝对路径或相对于调用目录的路径。

- `fish verify.fish` 复查已有文件。只修改 Lean 或映射后用 `fish verify.fish --sync`。要求全部覆盖时附加 `--strict`，脚本会把该选项传给每次 Python 检查。
- TeX 改稿并核对完成后用 `fish verify.fish --refresh`。需要新包时，部分验证用 `fish verify.fish --refresh --package`，全部验证用 `fish verify.fish --refresh --package --strict`。
- `--package` 可单独使用，也可跟在 `--sync` 或 `--refresh` 后面。组合命令先完成同步检查，再独立运行打包检查。打包失败时，已成功同步的文件仍保留，旧包不变。
