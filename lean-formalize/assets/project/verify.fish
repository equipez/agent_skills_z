#!/usr/bin/env fish
# Keep the project relative to this file and --tex / --aux relative to the caller.
argparse -n verify.fish -N 0 -x sync,refresh h/help sync refresh package strict tex= aux= -- $argv
or exit 2
if set -q _flag_help
    echo 'fish verify.fish [--sync | --refresh] [--package] [--strict] [--tex FILE] [--aux FILE]'
    echo '  默认        允许部分覆盖，比较 TeX 快照，构建并核对现有清单和公理'
    echo '  --strict    要求扫描到的每个算法和命题均有映射、可解析的编号并通过检查'
    echo '  --sync      TeX 未变时，更新审计、清单和依赖图并验证'
    echo '  --refresh   确认已核对新版 TeX 与 Lean 后，同步验证并更新快照'
    echo '  --package   独立构建、审计、导出、回放并在项目内生成新包'
    echo '  --tex FILE  指定主文件，默认在项目父目录查找快照记录的文件名'
    echo '  --aux FILE  指定已生成的编号文件。相对路径从调用目录计算'
    exit 0
end

set -l project (path dirname (path resolve (status filename)))
set -l skill "$HOME/.codex/skills/lean-formalize"
if set -q LEAN_FORMALIZE_HOME; and test -n "$LEAN_FORMALIZE_HOME"
    set skill "$LEAN_FORMALIZE_HOME"
else if set -q CODEX_HOME; and test -f "$CODEX_HOME/skills/lean-formalize/scripts/verify.py"
    set skill "$CODEX_HOME/skills/lean-formalize"
end
set -l script "$skill/scripts/verify.py"
if not test -f "$script"
    echo "找不到 $script，请安装 lean-formalize 或设置 LEAN_FORMALIZE_HOME。" >&2
    exit 1
end
for file in tex_map.json mapping.json MyPaper.lean lake-manifest.json
    if not test -f "$project/$file"
        echo "缺少 $project/$file，请先完成项目初始化、依赖解析、证明和映射。" >&2
        exit 1
    end
end
if not command -q lake; or not command -q lean
    set -gx PATH "$HOME/.elan/bin" $PATH
end
set -l args -I -B "$script" "$project"
if set -q _flag_strict
    set -a args --strict
end
if set -q _flag_tex
    set -a args "--tex=$_flag_tex"
end
if set -q _flag_aux
    set -a args "--aux=$_flag_aux"
end
if set -q _flag_refresh
    python3 $args --refresh
    or exit $status
else if set -q _flag_sync
    python3 $args --sync
    or exit $status
else if not set -q _flag_package
    python3 $args
    exit $status
end
if set -q _flag_package
    python3 $args --package
    exit $status
end
exit 0
