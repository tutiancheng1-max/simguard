# -*- coding: utf-8 -*-
"""
sgx.py —— sg.py 的 v2 功能：物理探针、探索态、REPORT/AUDIT 拆分、基线和取代标记、带版本的公共库。
由 sg.py 调用，不单独运行。
"""
import os
import pathlib
import re
import shutil
import stat

import sg
from sg import T

LIB_FILE = "LIB.json"
SUPERSEDED = "SUPERSEDED.json"
BASELINE = "CURRENT_BASELINE.json"
BASELINE_MD = "CURRENT_BASELINE.md"
AUDIT = "AUDIT.md"
PROBE_OPS = ("equals", "differs", "approx", "range", "nonzero", "finite", "one_of", "isotropic", "diagonal", "symmetric",
             "sum_approx", "all_equal", "ratio_within")
PHYSICS_HEADS = ("物理上发生了什么", "What happened physically")
GAPS_HEADS = ("没通过和没做", "Failed or not done")
CHECK_LABELS = {"resolution_convergence": ("分辨率收敛", "resolution convergence"),
                "independent_validation": ("独立校验", "independent validation"),
                "readback": ("模型读回", "model readback")}
HEXISH = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{12,64}\b")
JOBISH = re.compile(r"\b\d{4}-\d{6}-[A-Za-z0-9]{1,12}-[a-z0-9]{3}\b")


# ---------------------------------------------------------------- 物理探针：冻结的预测，没过就不许进入后面的阶段

def probe_schema_errors(gate):
    errs = []
    if "probes" not in gate:
        return errs                      # 旧判据没有这个字段
    probes = gate["probes"]
    if not isinstance(probes, list):
        return [T("probes 要是一个列表", "probes must be a list")]
    if not probes and not gate.get("probes_none_reason"):
        errs.append(T("probes 为空时要写 probes_none_reason：为什么没有能提前判断的物理量",
                      "empty probes need probes_none_reason: why no physical quantity can be judged early"))
    seen = set()
    for p in probes:
        if not isinstance(p, dict):
            errs.append(T(f"probes 的每一项都要是对象：{p!r}", f"every probe must be an object: {p!r}"))
            continue
        pid = p.get("id")
        if not pid or pid in seen:
            errs.append(T(f"探针的 id 不能为空或重复：{pid}", f"probe id missing or duplicated: {pid}"))
        seen.add(pid)
        for key, zh, en in (("basis", "预测从哪来，例如手算公式和代入的数", "where the prediction comes from, e.g. the hand formula and numbers"),
                            ("before", "没过时不许提交的阶段名列表", "stage names that must not be submitted if it fails"),
                            ("sources", "读哪些结果文件", "which result files to read"),
                            ("expect", "预测范围", "the predicted range")):
            if not p.get(key):
                errs.append(T(f"探针 {pid} 缺少 {key}（{zh}）", f"probe {pid} missing {key} ({en})"))
        if not isinstance(p.get("before") or [], list) or not isinstance(p.get("expect") or [], list) \
                or not isinstance(p.get("sources") or {}, dict):
            errs.append(T(f"探针 {pid}：before 和 expect 是列表，sources 是对象", f"probe {pid}: before and expect are lists, sources is an object"))
            continue
        for r in p.get("expect") or []:
            if r.get("op") not in PROBE_OPS:
                errs.append(T(f"探针 {pid} 的 op 只能是 {PROBE_OPS}", f"probe {pid}: op must be one of {PROBE_OPS}"))
            if r.get("op") in ("range", "ratio_within") and r.get("min") is None and r.get("max") is None:
                errs.append(T(f"探针 {pid} 的 {r['op']} 没有上下限，永远会过", f"probe {pid}: {r['op']} has no bounds and always passes"))
    return errs


def probe_result(run, p, frozen_ts):
    """返回 (PASS|FAIL|NOT_RUN, [原因])。结果文件必须是判据冻结之后写的，否则不是预测。"""
    missing = [rel for rel in p["sources"].values() if not (run / rel).is_file()]
    if missing:
        return "NOT_RUN", [T(f"还没有结果文件：{missing}", f"result files not there yet: {missing}")]
    old = [rel for rel in p["sources"].values() if frozen_ts and (run / rel).stat().st_mtime < frozen_ts - 2]
    if old:
        return "FAIL", [T(f"{old} 比判据冻结的时间还早：不是先预测后计算", f"{old} is older than the frozen gate: not a prediction")]
    sources, errs = sg.load_sources(run, p["sources"])
    if sources and not errs:
        errs += sg.nonfinite_errors(sources)
        errs += sg.evaluate_expect(p["expect"], sources)[0]
    return ("FAIL", errs) if errs else ("PASS", [])


def first_freeze_ts(run):
    lock_f = run / "gate.lock.json"
    if not lock_f.is_file():
        return None
    lock = sg.read_json(lock_f)
    stamps = [h.get("frozen_at") for h in lock.get("history", [])] + [lock.get("frozen_at")]
    try:
        return sg.datetime.datetime.fromisoformat(stamps[0]).timestamp()
    except (TypeError, ValueError):
        return None


def probe_states(run):
    run = pathlib.Path(run)
    gate_f = run / "gate.json"
    gate = sg.read_json(gate_f) if gate_f.is_file() else {}
    ts = first_freeze_ts(run)
    return [(p, *probe_result(run, p, ts)) for p in gate.get("probes") or []]


def probe_gate_errors(run, stage):
    """提交某个阶段前：挡在它前面的探针都要已经通过。"""
    states = probe_states(run)
    if not states:
        return []
    known = sorted({s for p, _, _ in states for s in p.get("before") or []})
    if not stage:
        return [T(f"判据里有物理探针，提交时要用 --stage 写明阶段（被探针挡住的阶段：{known}）",
                  f"the gate has physics probes, so submit needs --stage (stages behind a probe: {known})")]
    errs = []
    for p, status, why in states:
        if stage in p["before"] and status != "PASS":
            errs += [T(f"探针 {p['id']} {status}，不能提交 {stage}：{w}",
                       f"probe {p['id']} {status}, cannot submit {stage}: {w}") for w in why]
    if errs:
        errs.append(T("先停下来找原因并报告用户；不要改预测来迎合结果",
                      "stop, find the cause and tell the user; do not move the prediction to fit the result"))
    return errs


def probe_report_errors(run, overall):
    bad = [f"{p['id']} {s}" for p, s, _ in probe_states(run) if s != "PASS"]
    if bad and overall == "PASS":
        return [T(f"Overall 不能写 PASS：探针 {bad}", f"Overall cannot be PASS: probes {bad}")]
    return []


def cmd_probe(a):
    run = pathlib.Path(a.run_dir).resolve()
    lock_errs, _ = sg.gate_lock_errors(run)
    if lock_errs:
        return sg.fail_list(T("探针不可用", "probes unavailable"), lock_errs)
    states = [s for s in probe_states(run) if not a.stage or a.stage in s[0]["before"]]
    if not states:
        print(T("没有要判的探针", "no probes to judge"))
        return 0
    for p, status, why in states:
        print(f"[{status}] {p['id']} {p.get('name', '')}")
        for w in why:
            print(f"       - {w}")
    if any(s == "FAIL" for _, s, _ in states):
        return 1
    return 3 if any(s == "NOT_RUN" for _, s, _ in states) else 0


# ---------------------------------------------------------------- 探索态：可以调参，不能给 PASS；调参用过的数据不能再验收

def is_explore(gate):
    return isinstance(gate, dict) and gate.get("mode") == "explore"


def explore_errors(gate):
    errs = []
    if sg.has_placeholder(gate):
        errs.append(T(f"gate.json 还有 {sg.PLACEHOLDER} 没填", f"gate.json still has {sg.PLACEHOLDER} to fill in"))
    if not gate.get("question"):
        errs.append(T("缺少 question", "missing question"))
    if not gate.get("tunable"):
        errs.append(T("探索要写 tunable：允许调哪些参数、各自的物理范围",
                      "explore needs tunable: which parameters may change, and their physical range"))
    if not isinstance(gate.get("calibration_data"), list):
        errs.append(T("探索要写 calibration_data：调参时看了哪些数据（没有就写空列表）",
                      "explore needs calibration_data: data looked at while tuning (empty list if none)"))
    if type(gate.get("max_jobs")) is not int or gate["max_jobs"] < 1:
        errs.append(T("探索要写 max_jobs：最多提交几个任务", "explore needs max_jobs: the most jobs it may submit"))
    if gate.get("criteria"):
        errs.append(T("探索不写 criteria：要验收就另开一个 verify 运行",
                      "explore has no criteria: open a separate verify run to accept results"))
    return errs + probe_schema_errors(gate)


def data_key(x, base):
    """同一份数据换个写法也算同一份：是文件就按内容哈希，否则按文字。"""
    try:
        p = pathlib.Path(base) / str(x)
        if p.is_file():
            return "sha:" + sg.sha256_file(p)
    except OSError:
        pass
    return re.sub(r"[\s_\-]+", "", str(x)).casefold()


def owning_run(path):
    p = pathlib.Path(path).resolve()
    for d in [p] + list(p.parents):
        if (d / "gate.json").is_file() and (d / "manifest.json").is_file():
            return d
    return None


def upstream_paths(run, manifest):
    """所有声明过的上游：derived_from、reads、drivers、结果和读回文件，以及公共库发布时的来源目录。"""
    run = pathlib.Path(run)
    rb = manifest.get("readback") if isinstance(manifest.get("readback"), dict) else {}
    rels = (manifest.get("derived_from") or []) + declared_reads(manifest) + (manifest.get("drivers") or []) + \
        list(sg.result_sources(run, manifest).values()) + list((rb.get("sources") or {}).values()) + [rb.get("dump") or ""]
    out = [run / r for r in rels if r]
    for _, d in lib_dirs(manifest, sg.load_project(run)):
        f = d / LIB_FILE
        if f.is_file() and sg.read_json(f).get("from"):
            out.append(pathlib.Path(sg.read_json(f)["from"]))
    return out


def ancestor_calibration(run, manifest, seen=None):
    """沿所有声明过的上游往上收集调参时用过的数据。"""
    seen = {pathlib.Path(run).resolve()} if seen is None else seen
    used = {}
    for src in upstream_paths(run, manifest):
        r = owning_run(src)
        if not r or r in seen:
            continue
        seen.add(r)
        try:
            gate, man = sg.read_json(r / "gate.json"), sg.read_json(r / "manifest.json")
        except sg.UsageError:
            continue
        for d in gate.get("calibration_data") or []:
            used[data_key(d, r)] = f"{d} ← {r.name}"
        used.update(ancestor_calibration(r, man, seen))
    return used


def data_split_errors(run, manifest, gate):
    if is_explore(gate):
        return []
    run = pathlib.Path(run)
    used = {data_key(d, run): str(d) for d in gate.get("calibration_data") or []}
    used.update(ancestor_calibration(run, manifest))
    vdata = (gate.get("validation") or {}).get("data") or []
    made = []
    for d in vdata:                              # 验收数据不能是探索运行自己算出来的
        p = run / str(d)
        r = owning_run(p) if p.is_file() else None
        if r and r != run.resolve() and is_explore(sg.read_json(r / "gate.json")):
            made.append(T(f"验收数据 {d} 在探索运行 {r.name} 里，不算独立数据", f"validation data {d} is inside explore run {r.name}; not independent"))
    if made or not used:
        return made
    if not vdata:
        return [T(f"上游调参用过数据 {sorted(used.values())}：validation.data 要列出验收用的数据，且不能重复",
                  f"upstream tuning used data {sorted(used.values())}: validation.data must list the validation data, with no overlap")]
    return [T(f"{d} 已经用来调参（{used[data_key(d, run)]}），不能再拿来验收",
              f"{d} was already used for tuning ({used[data_key(d, run)]}), so it cannot validate")
            for d in vdata if data_key(d, run) in used]


def explore_submit_errors(gate, manifest):
    if is_explore(gate) and len(manifest.get("jobs") or []) >= gate.get("max_jobs", 0):
        return [T(f"探索的任务数到上限 max_jobs={gate.get('max_jobs')}：停下来整理结论，问用户要不要加",
                  f"explore hit max_jobs={gate.get('max_jobs')}: stop, summarise, and ask the user before adding more")]
    return []


def explore_source_errors(run, manifest):
    """验收结果不能直接读探索运行的文件。"""
    errs = []
    for rel in sg.result_sources(run, manifest).values():
        r = owning_run(pathlib.Path(run) / rel)
        if r and r != pathlib.Path(run).resolve() and is_explore(sg.read_json(r / "gate.json")):
            errs.append(T(f"结果来源 {rel} 在探索运行 {r.name} 里，不能当验收结果",
                          f"result source {rel} is inside explore run {r.name} and cannot be accepted as a result"))
    return errs


# ---------------------------------------------------------------- 报告拆分：REPORT.md 给人读，AUDIT.md 放核对表

def section(text, heads):
    """取某个标题（任意语言）下的正文；没有这个标题返回 None。"""
    for h in heads:
        m = re.search(rf"^#+\s*(?:[（(]?[\d.]+[)）]?|[（(]?[一二三四五六七八九十]+[)）]?)?[\s、.．]*{re.escape(h)}\s*[:：]?\s*$", text, re.M)
        if m:
            rest = text[m.end():]
            nxt = re.search(r"^#+\s", rest, re.M)
            return rest[:nxt.start()] if nxt else rest
    return None


def mentions(text, *names):
    low = text.casefold()
    for n in names:
        n = str(n or "").strip().casefold()
        if not n:
            continue
        if n.isascii():
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", low):
                return True
        elif n in low:
            return True
    return False


def codenames(text):
    """字母和数字反复交替的词（s1w145X1、P45C4lo）。只提醒：化学式和型号也可能长这样。"""
    text = re.sub(r"\]\([^)]*\)", "]", text)     # 链接路径不算
    toks = re.findall(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]{4,}(?![A-Za-z0-9_])", text)
    return sorted({t for t in toks if len(re.findall(r"[A-Za-z]+\d", t)) >= 2})


def split_report_errors(run, text, audit_text, checks, rows, gate):
    """REPORT.md 和 AUDIT.md 要一致；没通过和没做的项必须写在 REPORT.md 里。"""
    errs = []
    overall, a_overall = sg.parse_report(text)[0], sg.parse_report(audit_text)[0]
    if overall != a_overall:
        errs.append(T(f"REPORT.md 的 Overall（{overall}）和 AUDIT.md（{a_overall}）不一致",
                      f"Overall differs: REPORT.md {overall}, AUDIT.md {a_overall}"))
    body = section(text, PHYSICS_HEADS)
    if body is None or len(body.strip()) < 40:
        errs.append(T("REPORT.md 要有“物理上发生了什么”一段，先讲机制和数字",
                      "REPORT.md needs a 'What happened physically' section: mechanism and numbers first"))
    if not re.search(r"!\[[^\]]*\]\([^)]+\)", text) and not re.search(r"^(无图|No figure)\s*[:：]\s*\S", text, re.M):
        errs.append(T("REPORT.md 要放一张图，或写一行“无图：原因”", "REPORT.md needs a figure, or a line 'No figure: reason'"))
    for label, rx in ((T("任务号", "job id"), JOBISH), (T("哈希", "hash"), HEXISH)):
        m = rx.search(text)
        if m:
            errs.append(T(f"REPORT.md 里的{label} {m[0]} 放到 AUDIT.md", f"move the {label} {m[0]} from REPORT.md to AUDIT.md"))
    gaps = section(text, GAPS_HEADS)
    if gaps is None:
        return errs + [T("REPORT.md 要有“没通过和没做”一段（都通过就写“无”）",
                         "REPORT.md needs a 'Failed or not done' section (write 'None' if all passed)")]
    need = []
    for c in gate.get("criteria") or []:
        mine = [r for r in rows if r and r[0] == str(c.get("id"))]
        if len(mine) == 1 and sg.verdict_of(mine[0][-1]) in ("FAIL", "NOT_DONE"):
            need.append((c.get("id"), c.get("metric")))
    need += [(n, *CHECK_LABELS.get(n, ())) for n, (s, _) in checks.items() if s in ("FAIL", "NOT_DONE")]
    need += [(p["id"], p.get("name")) for p, s, _ in probe_states(run) if s != "PASS"]
    for names in need:
        if not mentions(gaps, *names):
            errs.append(T(f"{names[0]} 没通过或没做，REPORT.md 的“没通过和没做”要写出来（用编号或名称都行）",
                          f"{names[0]} failed or was not done; list it in 'Failed or not done' in REPORT.md (id or name)"))
    codes = codenames(text)
    if codes:
        print(T(f"提醒：REPORT.md 里像内部代号的词 {codes[:8]}，换成读者能懂的话，或放到 AUDIT.md",
                f"note: these look like internal codenames in REPORT.md: {codes[:8]}; use plain words or move them to AUDIT.md"))
    n = len(text.splitlines())
    if n > 60:
        print(T(f"提醒：REPORT.md 有 {n} 行；核对细节放 AUDIT.md", f"note: REPORT.md has {n} lines; move audit detail to AUDIT.md"))
    return errs


# ---------------------------------------------------------------- 取代标记和基线

def project_root(a, near):
    project = sg.load_project(near)
    return pathlib.Path(getattr(a, "root", None) or project.get("_root") or pathlib.Path(near).parent).resolve()


def has_marker(run, project):
    return any(list(d.glob(m)) for d in sg.marker_dirs(pathlib.Path(run), project) for m in sg.reuse_markers(project))


def superseded_notes(run, manifest):
    notes = []
    for src in manifest.get("derived_from") or []:
        p = (pathlib.Path(run) / src).resolve()
        for d in [p] + list(p.parents):
            f = d / SUPERSEDED
            if f.is_file():
                by = sg.read_json(f).get("by")
                notes.append(T(f"{src} 已被取代（{by}）", f"{src} is superseded (by {by})"))
                break
    return notes


def cmd_supersede(a):
    old, new = pathlib.Path(a.old).resolve(), pathlib.Path(a.by).resolve()
    for d in (old, new):
        if not d.is_dir():
            raise sg.UsageError(T(f"找不到目录：{d}", f"directory not found: {d}"))
    if old == new:
        raise sg.UsageError(T("不能取代自己", "a run cannot supersede itself"))
    if (new / SUPERSEDED).is_file():
        raise sg.UsageError(T(f"{new} 自己已被取代", f"{new} is itself superseded"))
    sg.write_json(old / SUPERSEDED, {"by": str(new), "reason": a.reason, "at": sg.now_iso()})
    print(T(f"已标记 {old.name} 被 {new.name} 取代；旧数字仍可做回归对照，但不要再当当前结果引用",
            f"marked {old.name} as superseded by {new.name}; old numbers may serve as regression data, not as current results"))
    return 0


def cmd_promote(a):
    run = pathlib.Path(a.run_dir).resolve()
    project, root = sg.load_project(run), project_root(a, run)
    errs = []
    if not (run / "provenance.json").is_file():
        errs.append(T("没有 provenance.json：先让 sg.py report 通过", "no provenance.json: sg.py report must pass first"))
    if (run / "gate.json").is_file() and is_explore(sg.read_json(run / "gate.json")):
        errs.append(T("探索运行不能当基线", "an explore run cannot be a baseline"))
    if has_marker(run, project):
        errs.append(T("这个运行标了不可复用", "this run is marked do-not-reuse"))
    if (run / SUPERSEDED).is_file():
        errs.append(T("这个运行已被取代", "this run is superseded"))
    rep = run / "REPORT.md"
    overall = sg.parse_report(rep.read_text(encoding="utf-8-sig"))[0] if rep.is_file() else None
    if overall not in ("PASS", "PARTIAL"):
        errs.append(T(f"Overall={overall}，不能当基线", f"Overall={overall} cannot be a baseline"))
    if errs:
        return sg.fail_list(T("不能设为基线", "cannot promote"), errs)
    f = root / BASELINE
    data = sg.read_json(f) if f.is_file() else {"slots": {}, "history": []}
    prev = data["slots"].get(a.slot)
    entry = {"run": os.path.relpath(run, root).replace("\\", "/"), "overall": overall, "at": sg.now_iso(),
             "approval": a.approved, "provenance_sha256": sg.sha256_file(run / "provenance.json")}
    if prev and prev["run"] != entry["run"]:
        data["history"].append(dict(prev, slot=a.slot, replaced_at=entry["at"]))
    data["slots"][a.slot] = entry
    sg.write_json(f, data)
    lines = ["# " + T("当前基线", "Current baseline"), "",
             T("由 `sg.py promote` 生成，不要手改。", "Generated by `sg.py promote`; do not edit by hand."), "",
             T("| 用途 | 运行 | 结论 | 用户同意 | 时间 |", "| slot | run | overall | user approval | time |"), "|---|---|---|---|---|"]
    lines += [f"| {s} | [{e['run']}]({e['run']}/REPORT.md) | {e['overall']} | {e['approval']} | {e['at']} |"
              for s, e in sorted(data["slots"].items())]
    (root / BASELINE_MD).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(T(f"基线 {a.slot} → {entry['run']}（{overall}）", f"baseline {a.slot} → {entry['run']} ({overall})"))
    if prev and prev["run"] != entry["run"]:
        print(T(f"原基线 {prev['run']} 记入历史；要标记它已被取代，用 sg.py supersede",
                f"previous baseline {prev['run']} kept in history; mark it with sg.py supersede if it is obsolete"))
    return 0


def baseline_entries(root):
    f = pathlib.Path(root) / BASELINE
    return sg.read_json(f).get("slots", {}) if f.is_file() else {}


def cmd_baseline(a):
    root = project_root(a, pathlib.Path.cwd())
    project = sg.load_project(root)
    slots, bad = baseline_entries(root), 0
    if not slots:
        print(T(f"{root} 还没有基线", f"no baseline under {root}"))
        return 0
    for slot, e in sorted(slots.items()):
        run = (root / e["run"]).resolve()
        prov, probs = run / "provenance.json", []
        if not prov.is_file():
            probs.append(T("运行或来源记录不见了", "run or provenance is gone"))
        elif sg.sha256_file(prov) != e["provenance_sha256"]:
            probs.append(T("设为基线后重新出过报告", "report was regenerated after promotion"))
        if run.is_dir() and has_marker(run, project):
            probs.append(T("已标记不可复用", "marked do-not-reuse"))
        if (run / SUPERSEDED).is_file():
            probs.append(T("已被取代", "superseded"))
        bad += bool(probs)
        print(f"{slot}: {e['run']} {e['overall']}" + (("  ! " + "; ".join(probs)) if probs else ""))
    return 1 if bad else 0


# ---------------------------------------------------------------- 带版本的公共库：发布后只读，运行按版本引用

def lib_root(project):
    root = project.get("_root")
    return pathlib.Path(root, project.get("code_library", "code")).resolve() if root else None


def lib_paths(d):
    return [f for f in sorted(d.rglob("*")) if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"]


def lib_files(d):
    return {f.relative_to(d).as_posix(): sg.sha256_file(f) for f in lib_paths(d) if f.name != LIB_FILE}


def cmd_lib_publish(a):
    src = pathlib.Path(a.src).resolve()
    if not src.is_dir():
        raise sg.UsageError(T(f"找不到目录：{src}", f"directory not found: {src}"))
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", a.module):
        raise sg.UsageError(T("模块名只能用字母、数字和下划线", "module name: letters, digits and underscore only"))
    project = sg.load_project(src)
    root = pathlib.Path(a.root).resolve() if a.root else lib_root(project)
    if not root:
        raise sg.UsageError(T("找不到 simguard.project.json，用 --root 指定公共库目录",
                              "no simguard.project.json; give the library dir with --root"))
    hits = sg.scan_paths([src], project)
    if hits:
        return sg.fail_list(T("公共库里有已知的错误写法", "known-bad patterns in the library"),
                            [f"{f}:{n} [{r}] {w}" for f, n, r, w in hits])
    if has_marker(src, project):
        return sg.fail_list(T("不能发布", "cannot publish"), [T("来源标了不可复用", "source is marked do-not-reuse")])
    digest = lib_files(src)
    if not digest:
        raise sg.UsageError(T("目录里没有文件", "directory has no files"))
    mod = root / a.module
    nums = sorted(int(d.name[1:]) for d in mod.glob("v*") if re.fullmatch(r"v\d+", d.name)) if mod.is_dir() else []
    for n in nums:
        f = mod / f"v{n}" / LIB_FILE
        if f.is_file() and sg.read_json(f).get("files") == digest:
            print(T(f"内容和 {a.module}/v{n} 完全相同，不重复发布", f"identical to {a.module}/v{n}, not published again"))
            return 0
    dst = mod / f"v{max(nums, default=0) + 1}"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", LIB_FILE))
    sg.write_json(dst / LIB_FILE, {"module": a.module, "version": dst.name, "from": str(src), "note": a.note,
                                   "at": sg.now_iso(), "files": lib_files(dst)})
    for f in lib_paths(dst):
        f.chmod(stat.S_IREAD)
    print(T(f"已发布 {a.module}/{dst.name} → {dst}", f"published {a.module}/{dst.name} → {dst}"))
    return 0


def lib_dirs(manifest, project):
    root = lib_root(project)
    ok = [r for r in manifest.get("libs") or [] if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*/v\d+", str(r))]
    return [(r, (root / r).resolve()) for r in ok] if root else []


def lib_errors(manifest, project):
    refs, found, errs = manifest.get("libs") or [], dict(lib_dirs(manifest, project)), []
    for ref in refs:
        d = found.get(ref)
        if d is None:
            errs.append(T(f"libs 要写成 模块/v数字，例如 tracker/v2，且项目要有 simguard.project.json：{ref}",
                          f"libs must look like module/vN, e.g. tracker/v2, and need a simguard.project.json: {ref}"))
        elif not (d / LIB_FILE).is_file():
            errs.append(T(f"公共库没有 {ref}：先用 sg.py lib publish 发布", f"library has no {ref}: publish it with sg.py lib publish"))
        else:
            if lib_files(d) != sg.read_json(d / LIB_FILE).get("files"):
                errs.append(T(f"{ref} 在发布后被改过；要改就发布新版本", f"{ref} changed after publishing; publish a new version instead"))
            if has_marker(d, project):
                errs.append(T(f"{ref} 标了不可复用", f"{ref} is marked do-not-reuse"))
    return errs


def lib_ref_errors(run, manifest, project, script):
    """代码里写的公共库版本要和 manifest.libs 一致：只改了清单、没改 import 路径时，跑的还是旧版。"""
    root, libs = lib_root(project), set(manifest.get("libs") or [])
    mods = [d.name for d in root.iterdir() if d.is_dir() and any(d.glob(f"v*/{LIB_FILE}"))] if root and root.is_dir() else []
    errs, seen = [], set()
    own = set(sg.scan_targets(pathlib.Path(run), manifest, script))
    for f in sorted(own | {p for p in lib_inputs(manifest, project) if p.suffix.lower() in sg.CODE_EXT}) if mods else []:
        for no, code in code_lines(f):
            for mod in mods:
                # tracker/v1、tracker\\v1、"tracker" / "v1"、("tracker", "v1")
                for m in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(mod)}[\"'\s]*[,/\\][\"'\s/\\]*(v\d+)(?![A-Za-z0-9_])", code):
                    ref = f"{mod}/{m[1]}"
                    if f in own:
                        seen.add(ref)
                    if ref not in libs:
                        errs.append(T(f"{f}:{no} 用的是 {ref}，manifest.libs 里是 {sorted(libs) or '空'}",
                                      f"{f}:{no} uses {ref}, but manifest.libs has {sorted(libs) or 'nothing'}"))
    for ref in sorted(libs - seen):
        print(T(f"提醒：manifest.libs 写了 {ref}，代码里没找到这个版本的路径，请确认真的用上了",
                f"note: manifest.libs has {ref} but no code path mentions that version; check it is really used"))
    return errs


def lib_inputs(manifest, project):
    return {f for _, d in lib_dirs(manifest, project) if d.is_dir() for f in lib_paths(d)}


# ---------------------------------------------------------------- 跨运行引用：要声明，不全禁

def strip_comment(line, suffix):
    mark = {".py": "#", ".m": "%", ".ps1": "#", ".java": "//", ".lsf": "#"}.get(suffix)
    return line.split(mark, 1)[0] if mark else line


def code_lines(f):
    """去掉注释和三引号文字后的 (行号, 代码)。"""
    text = f.read_text(encoding="utf-8", errors="replace")
    if f.suffix.lower() == ".py":                # 三引号文字多半是说明；换行保留，行号不变
        text = re.sub(r"(\"{3}|'{3}).*?\1", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    return [(no, strip_comment(line, f.suffix.lower())) for no, line in enumerate(text.splitlines(), 1)]


def declared_reads(manifest):
    return [r if isinstance(r, str) else r.get("path", "") for r in manifest.get("reads") or []]


def cross_run_hits(run, manifest):
    """代码里提到了别的运行目录，却没写进 derived_from 或 reads。"""
    run = pathlib.Path(run).resolve()
    said = " ".join(map(str, (manifest.get("derived_from") or []) + declared_reads(manifest)))
    names = [d.name for d in run.parent.iterdir()
             if d.is_dir() and d != run and len(d.name) >= 6 and d.name not in said and (d / "manifest.json").is_file()]
    hits = []
    for f in sg.run_code_files(run) if names else []:
        for no, code in code_lines(f):
            hits += [(f, no, n) for n in names if re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", code)]
    return hits


def cross_run_errors(run, manifest, project):
    msgs = [T(f"{f}:{n} 用到了 {name}，但 derived_from 和 reads 里都没写",
              f"{f}:{n} uses {name}, which is not in derived_from or reads") for f, n, name in cross_run_hits(run, manifest)]
    if project.get("strict_cross_run"):
        return msgs
    for m in msgs:
        print(T(f"提醒：{m}", f"note: {m}"))
    return []


# ---------------------------------------------------------------- 按哈希追踪：同一份有错的代码被复制到了哪里

MIN_HASH_BYTES = 64      # 空的 __init__.py 之类不算


def code_hashes(path):
    path = pathlib.Path(path)
    files = [path] if path.is_file() else list(sg.iter_files([path], sg.CODE_EXT))
    known = {sg.sha256_file(f) for f in sg.ASSETS.rglob("*") if f.is_file()}    # skill 自带模板不算
    out = {sg.sha256_file(f): f for f in files if f.stat().st_size >= MIN_HASH_BYTES}
    return {h: f for h, f in out.items() if h not in known}


def same_code_runs(bad_hashes, runs):
    """返回 {运行: [(它的文件, 有错的原文件)]}。"""
    out = {}
    for r in runs if bad_hashes else []:
        hits = [(f, bad_hashes[h]) for f, h in ((f, sg.sha256_file(f)) for f in sg.run_code_files(r)
                                                if f.stat().st_size >= MIN_HASH_BYTES) if h in bad_hashes]
        if hits:
            out[r] = hits
    return out
