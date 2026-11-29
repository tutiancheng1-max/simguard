# -*- coding: utf-8 -*-
"""探针、探索态、报告拆分、基线、公共库和按哈希追踪。每项都有一个故意做错的版本。"""
import os

os.environ["SIMGUARD_LANG"] = "zh"

import json
import pathlib
import stat
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_sg import Base, ROOT, run

SCRIPTS = ROOT / "skills" / "sim-guard" / "scripts"
PROBE = {"id": "P1", "name": "单尖电流", "basis": "FN 手算 68 pA", "before": ["track"],
         "sources": {"main": "main.json"}, "expect": [{"select": "main:I", "op": "range", "min": 2e-11, "max": 2e-10}]}


class V2(Base):
    def setUp(self):
        super().setUp()
        (self.dir / "simguard.project.json").write_text("{}", encoding="utf-8")
        self.gate["probes"] = [json.loads(json.dumps(PROBE))]

    def result(self, value):
        (self.run_dir / "main.json").write_text(json.dumps(value), encoding="utf-8")

    def pre(self, *extra):
        return run("preflight", self.run_dir, "--script", self.script, *extra)

    def amend_manifest(self, **kw):
        self.manifest.update(kw)
        (self.run_dir / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def make_run(self, name, gate=None, manifest=None, **files):
        d = self.dir / name
        d.mkdir()
        (d / "gate.json").write_text(json.dumps(gate or {}), encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps(manifest or {}), encoding="utf-8")
        for f, text in files.items():
            (d / f.replace("__", ".")).write_text(text, encoding="utf-8")
        return d


class Probes(V2):
    def test_wrong_magnitude_stops_next_stage(self):
        """M1f 那类错误：电流低很多个量级，后面的阶段不许提交。"""
        self.ready()
        self.assertEqual(self.pre("--stage", "main").returncode, 0)      # 探针前面的阶段不受影响
        self.assertIn("还没有结果文件", self.pre("--stage", "track").stdout)
        self.result({"I": 3.8e-18})
        r = self.pre("--stage", "track")
        self.assertEqual(r.returncode, 1)
        self.assertIn("P1 FAIL", r.stdout)
        self.assertEqual(run("probe", self.run_dir).returncode, 1)
        self.result({"I": 7e-11})
        self.assertEqual(self.pre("--stage", "track").returncode, 0)

    def test_stage_required_with_probes(self):
        self.ready()
        self.assertIn("--stage", self.pre().stdout)

    def test_probe_not_run_exit_code(self):
        self.ready()
        self.assertEqual(run("probe", self.run_dir).returncode, 3)

    def test_result_older_than_freeze_is_not_a_prediction(self):
        self.result({"I": 7e-11})
        old = time.time() - 3600
        os.utime(self.run_dir / "main.json", (old, old))
        self.ready()
        self.assertIn("不是先预测后计算", run("probe", self.run_dir).stdout)

    def test_nan_fails(self):
        self.ready()
        (self.run_dir / "main.json").write_text('{"I": NaN}', encoding="utf-8")
        self.assertEqual(run("probe", self.run_dir).returncode, 1)

    def test_bad_probe_definitions_cannot_freeze(self):
        for change in ({"basis": ""}, {"before": []}, {"expect": [{"select": "main:I", "op": "range"}]},
                       {"expect": [{"select": "main:I", "op": "present"}]}, {"before": "track"}):
            self.gate["probes"] = [dict(PROBE, **change)]
            self.write()
            self.assertEqual(run("freeze", self.run_dir).returncode, 1, change)

    def test_empty_probes_need_reason(self):
        self.gate["probes"] = []
        self.write()
        self.assertEqual(run("freeze", self.run_dir).returncode, 1)
        self.gate["probes_none_reason"] = "纯后处理，没有能提前判断的量"
        self.ready()
        self.assertEqual(self.pre().returncode, 0)

    def test_mixed_constant_caught(self):
        """M1e 那类错误：同一个功函数在两处用了不同的值。"""
        self.gate["probes"][0]["expect"] = [{"op": "all_equal", "keys": ["main:phi_emit", "main:phi_dw"]}]
        self.ready()
        self.result({"phi_emit": 4.10, "phi_dw": 4.5})
        self.assertIn("应该是同一个值", run("probe", self.run_dir).stdout)
        self.result({"phi_emit": 4.5, "phi_dw": 4.5})
        self.assertEqual(run("probe", self.run_dir).returncode, 0)

    def test_ratio_within(self):
        self.gate["probes"][0]["expect"] = [{"op": "ratio_within", "keys": ["main:I", "main:ref"], "min": 0.33, "max": 3}]
        self.ready()
        self.result({"I": 3.8e-18, "ref": 6.8e-11})
        self.assertEqual(run("probe", self.run_dir).returncode, 1)
        self.result({"I": 5e-11, "ref": 6.8e-11})
        self.assertEqual(run("probe", self.run_dir).returncode, 0)

    def test_sweep_refuses_stage_behind_failed_probe(self):
        sys.path.insert(0, str(SCRIPTS))
        import sweep
        self.ready()
        self.result({"I": 3.8e-18})
        rec = {}
        sweep.submit_stage("no-simq", self.run_dir, {"solver": "comsol", "line": "x"}, {"name": "track", "script": "run.ps1"}, rec)
        self.assertEqual((rec["status"], rec["cause"]), ("needs_attention", "probe"))


class Explore(V2):
    def explore_gate(self):
        return {"mode": "explore", "question": "q", "tunable": ["cone angle 10-40 deg"],
                "calibration_data": ["PSI current level"], "max_jobs": 1, "probes": [], "probes_none_reason": "x"}

    def test_template_and_freeze(self):
        d = self.dir / "ex"
        self.assertEqual(run("init", d, "--mode", "explore").returncode, 0)
        self.assertFalse((d / "AUDIT.md").exists())
        self.assertEqual(run("freeze", d).returncode, 1)
        (d / "gate.json").write_text(json.dumps(self.explore_gate()), encoding="utf-8")
        self.assertEqual(run("freeze", d).returncode, 0)

    def test_explore_cannot_claim_pass(self):
        self.gate = self.explore_gate()
        self.ready()
        rep = self.run_dir / "REPORT.md"
        rep.write_text("# x\n\nOverall: PASS\n", encoding="utf-8")
        self.assertIn("不能给 PASS", run("report", self.run_dir).stdout)
        rep.write_text("# x\n\nOverall: EXPLORE\n", encoding="utf-8")
        self.assertEqual(run("report", self.run_dir).returncode, 0)

    def test_criteria_not_allowed(self):
        self.gate = dict(self.explore_gate(), criteria=[{"id": "G1"}])
        self.write()
        self.assertEqual(run("freeze", self.run_dir).returncode, 1)

    def test_job_budget(self):
        self.gate = self.explore_gate()
        self.ready()
        self.assertEqual(self.pre().returncode, 0)
        self.amend_manifest(jobs=["1128-120000-demo-abc"])
        self.assertIn("max_jobs=1", self.pre().stdout)

    def test_calibration_data_cannot_validate(self):
        """循环论证：用 PSI 的数据调锥角，再拿同一份数据验收。"""
        ex = self.make_run("explore1", self.explore_gate())
        self.make_run("mid", {}, {"derived_from": [str(ex)]})
        self.gate["probes"], self.gate["probes_none_reason"] = [], "x"
        self.gate["validation"]["data"] = ["psi-current  LEVEL"]
        self.manifest["derived_from"] = [str(self.dir / "mid")]          # 隔一层也要查到
        self.ready()
        self.assertIn("已经用来调参", self.pre().stdout)
        self.gate["validation"]["data"] = []
        self.write()
        run("freeze", self.run_dir, "--amend", "t")
        self.assertIn("validation.data 要列出", self.pre().stdout)
        self.gate["validation"]["data"] = ["PSI spot size"]
        self.write()
        run("freeze", self.run_dir, "--amend", "t")
        r = self.pre()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_every_declared_upstream_is_checked(self):
        """写在 reads、drivers 或结果来源里，也绕不过循环论证检查。"""
        ex = self.make_run("explore1", self.explore_gate(), d__py="x = 1\n", r__json="{}")
        self.gate["validation"]["data"] = ["PSI current level"]
        sys.path.insert(0, str(SCRIPTS))
        import sgx
        for m in ({"reads": [{"path": str(ex)}]}, {"reads": [str(ex / "r.json")]}, {"drivers": [str(ex / "d.py")]},
                  {"result_sources": {"r": "../explore1/r.json"}}, {"outputs": ["../explore1/r.json"]},
                  {"readback": {"sources": {"r": "../explore1/r.json"}}}, {"readback": {"dump": "../explore1/r.json"}}):
            self.assertTrue(sgx.data_split_errors(self.run_dir, m, self.gate), m)
        self.assertFalse(sgx.data_split_errors(self.run_dir, {"reads": [str(self.dir)]}, self.gate))

    def test_library_published_from_explore_run(self):
        ex = self.make_run("explore1", self.explore_gate(), t__py="x = 1\n")
        d = self.dir / "code" / "tracker" / "v1"
        d.mkdir(parents=True)
        (d / "LIB.json").write_text(json.dumps({"from": str(ex), "files": {}}), encoding="utf-8")
        self.gate["validation"]["data"] = ["PSI current level"]
        sys.path.insert(0, str(SCRIPTS))
        import sgx
        self.assertTrue(sgx.data_split_errors(self.run_dir, {"libs": ["tracker/v1"]}, self.gate))

    def test_explore_output_is_not_validation_data(self):
        self.make_run("explore1", dict(self.explore_gate(), calibration_data=[]), r__json="{}")
        self.gate["validation"]["data"] = ["../explore1/r.json"]
        sys.path.insert(0, str(SCRIPTS))
        import sgx
        self.assertIn("不算独立数据", sgx.data_split_errors(self.run_dir, {}, self.gate)[0])

    def test_same_file_under_other_name_is_same_data(self):
        ex = self.make_run("explore1", dict(self.explore_gate(), calibration_data=["d.csv"]), d__csv="1,2,3")
        (self.run_dir / "renamed.csv").write_text("1,2,3", encoding="utf-8")
        self.gate["probes"], self.gate["probes_none_reason"] = [], "x"
        self.gate["validation"]["data"] = ["renamed.csv"]
        self.manifest["derived_from"] = [str(ex)]
        self.ready()
        self.assertIn("已经用来调参", self.pre().stdout)

    def test_result_from_explore_run_refused(self):
        self.make_run("explore1", self.explore_gate(), r__json="{}")
        self.manifest["result_sources"] = {"r": "../explore1/r.json"}
        self.write()
        sys.path.insert(0, str(SCRIPTS))
        import sgx
        self.assertTrue(sgx.explore_source_errors(self.run_dir, self.manifest))


class SplitReport(V2):
    BODY = "栅压升高后尖端场强变大，电流按 FN 关系上升，和手算预测 68 pA 相差约 3%，光斑基本不变，所以窗口只移动了一点点。"

    def files(self, r_overall="PARTIAL", a_overall="PARTIAL", g1="PASS", conv="NOT_DONE", gaps="分辨率收敛没做。", extra="", fig="无图：只有一个数"):
        (self.run_dir / "REPORT.md").write_text(
            f"# t\n\nOverall: {r_overall}\n\n## 物理上发生了什么\n\n{self.BODY}\n{extra}\n{fig}\n\n## 没通过和没做\n\n{gaps}\n\n## 下一步\n\n无\n",
            encoding="utf-8")
        (self.run_dir / "AUDIT.md").write_text(
            f"Overall: {a_overall}\n\n| G1 | 2 | >=1 | {g1} |\n| resolution_convergence | {conv} | {'x' if conv == 'PASS' else ''} |\n"
            "| independent_validation | PASS | x |\n| readback | PASS | x |\n", encoding="utf-8")

    def setUp(self):
        super().setUp()
        self.gate["criteria"][0]["metric"] = "光斑大小"
        self.ready()
        self.result({"I": 7e-11})

    def rep(self):
        return run("report", self.run_dir)

    def test_good_split(self):
        self.files()
        r = self.rep()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_audit_required(self):
        self.files()
        (self.run_dir / "AUDIT.md").unlink()
        self.assertIn("缺少 AUDIT.md", self.rep().stdout)

    def test_overall_mismatch(self):
        self.files(r_overall="PASS")
        self.assertIn("不一致", self.rep().stdout)

    def test_hidden_failure_caught(self):
        self.files(gaps="无", g1="FAIL")
        out = self.rep().stdout
        self.assertIn("G1 没通过或没做", out)
        self.assertIn("resolution_convergence 没通过或没做", out)
        self.files(gaps="光斑大小超标；分辨率收敛没做。", g1="FAIL")
        self.assertEqual(self.rep().returncode, 0)

    def test_failed_probe_must_be_reported_and_blocks_pass(self):
        self.result({"I": 3.8e-18})
        self.files(r_overall="PASS", a_overall="PASS", conv="PASS", gaps="无")
        out = self.rep().stdout
        self.assertIn("Overall 不能写 PASS：探针", out)
        self.assertIn("P1 没通过或没做", out)

    def test_job_ids_and_hashes_belong_in_audit(self):
        self.files(extra="job 1127-195825-FEA-fdn")
        self.assertIn("任务号", self.rep().stdout)
        self.files(extra="sha 1ae60693f1d4")
        self.assertIn("哈希", self.rep().stdout)

    def test_numbered_headings_accepted(self):
        for a, b in (("## 1. ", "## 2. "), ("## 一、", "## 二、"), ("## （1）", "## （2）"), ("### 3 ", "### 4 ")):
            self.files()
            f = self.run_dir / "REPORT.md"
            t = f.read_text(encoding="utf-8")
            f.write_text(t.replace("## 物理上发生了什么", a + "物理上发生了什么：").replace("## 没通过和没做", b + "没通过和没做"), encoding="utf-8")
            r = self.rep()
            self.assertEqual(r.returncode, 0, r.stdout)
        self.files()
        t = f.read_text(encoding="utf-8")
        f.write_text(t.replace("物理上发生了什么", "别的标题"), encoding="utf-8")
        self.assertEqual(self.rep().returncode, 1)

    def test_codenames_are_only_a_note(self):
        self.files(extra="算例 s1w145X1 和 P45C4lo，材料 Al2O3，准直极 M1g")
        r = self.rep()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("P45C4lo", r.stdout)
        self.assertIn("s1w145X1", r.stdout)
        self.assertNotIn("M1g", r.stdout)

    def test_physics_and_figure_required(self):
        self.files(fig="")
        self.assertIn("放一张图", self.rep().stdout)


class Baseline(V2):
    def good_run(self, name, overall="PASS"):
        return self.make_run(name, {"criteria": []}, provenance__json="{}", REPORT__md=f"Overall: {overall}\n")

    def promote(self, d, slot="source"):
        return run("promote", d, "--slot", slot, "--approved", "用户：就用这个")

    def test_promote_replace_and_check(self):
        a, b = self.good_run("run_a"), self.good_run("run_b", "PARTIAL")
        self.assertEqual(self.promote(a).returncode, 0)
        self.assertEqual(self.promote(b).returncode, 0)
        data = json.loads((self.dir / "CURRENT_BASELINE.json").read_text(encoding="utf-8"))
        self.assertEqual((data["slots"]["source"]["run"], data["history"][0]["run"]), ("run_b", "run_a"))
        self.assertIn("run_b", (self.dir / "CURRENT_BASELINE.md").read_text(encoding="utf-8"))
        self.assertEqual(run("baseline", "--root", self.dir).returncode, 0)
        (b / "provenance.json").write_text('{"x": 1}', encoding="utf-8")
        self.assertEqual(run("baseline", "--root", self.dir).returncode, 1)

    def test_failed_explore_or_superseded_cannot_be_promoted(self):
        self.assertEqual(self.promote(self.good_run("run_f", "FAIL")).returncode, 1)
        self.assertEqual(self.promote(self.make_run("run_e", {"mode": "explore"}, provenance__json="{}",
                                                    REPORT__md="Overall: PASS\n")).returncode, 1)
        a, b = self.good_run("run_a"), self.good_run("run_b")
        self.assertEqual(run("supersede", a, "--by", b, "--reason", "r").returncode, 0)
        self.assertEqual(self.promote(a).returncode, 1)
        self.assertNotEqual(run("supersede", b, "--by", a, "--reason", "r").returncode, 0)

    def test_superseded_parent_is_only_a_note(self):
        a, b = self.good_run("run_a"), self.good_run("run_b")
        run("supersede", a, "--by", b, "--reason", "r")
        self.manifest["derived_from"] = [str(a)]
        self.ready()
        r = self.pre("--stage", "main")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("已被取代", r.stdout)

    def test_taint_warns_about_baseline(self):
        a = self.good_run("run_a")
        self.promote(a)
        self.assertIn("当前基线 source 受影响", run("taint", a, "--reason", "r", "--root", self.dir).stdout)


class Library(V2):
    CODE = "def step(x):\n    # 真实代码要比 64 字节长，否则按哈希追踪时会被忽略\n    return x * 2.0\n"

    def publish(self, text=None, module="tracker"):
        src = self.dir / "dev"
        src.mkdir(exist_ok=True)
        (src / "t.py").write_text(text or self.CODE, encoding="utf-8")
        return run("lib", "publish", src, "--module", module, "--note", "n")

    def tearDown(self):
        for f in self.dir.rglob("*"):         # 只读文件删不掉会让临时目录清理失败
            if f.is_file():
                f.chmod(stat.S_IWRITE | stat.S_IREAD)

    def test_versions_and_readonly(self):
        self.assertEqual(self.publish().returncode, 0)
        self.assertIn("不重复发布", self.publish().stdout)
        self.publish(self.CODE + "\n# v2\n")
        self.assertTrue((self.dir / "code" / "tracker" / "v2" / "LIB.json").is_file())
        f = self.dir / "code" / "tracker" / "v1" / "t.py"
        with self.assertRaises(PermissionError):
            f.write_text("x", encoding="utf-8")

    def test_modified_version_blocks(self):
        self.publish()
        self.manifest["libs"] = ["tracker/v1"]
        self.ready()
        self.assertEqual(self.pre("--stage", "main").returncode, 0)
        receipt = json.loads((self.run_dir / ".simguard" / "receipt.json").read_text(encoding="utf-8"))
        self.assertTrue(any(k.endswith("t.py") for k in receipt["inputs"]))
        f = self.dir / "code" / "tracker" / "v1" / "t.py"
        f.chmod(stat.S_IWRITE | stat.S_IREAD)
        f.write_text("tampered", encoding="utf-8")
        self.assertIn("发布后被改过", self.pre("--stage", "main").stdout)

    def test_code_uses_other_version_than_manifest(self):
        """清单升到 v2，脚本里还在用 v1。"""
        self.publish()
        self.publish(self.CODE + "\n# v2\n")
        self.manifest["libs"] = ["tracker/v2"]
        self.ready()
        drv = self.run_dir / "drv.py"
        for line in ("sys.path.insert(0, '../../code/tracker/v1')", "p = r'..\\..\\code\\tracker\\v1'",
                     "p = '..\\\\code\\\\tracker\\\\v1'", "p = ROOT / 'code' / 'tracker' / 'v1'",
                     "p = os.path.join('code', 'tracker', 'v1')"):
            drv.write_text(line + "\n", encoding="utf-8")
            r = self.pre("--stage", "main")
            self.assertEqual(r.returncode, 1, line)
            self.assertIn("用的是 tracker/v1", r.stdout)
        drv.write_text("# 以前用 tracker/v1\nprint('tracker v1 is old')\np = 'code/tracker/v2'\n", encoding="utf-8")
        r = self.pre("--stage", "main")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("没找到这个版本", r.stdout)
        drv.write_text("x = 1\n", encoding="utf-8")
        self.assertIn("没找到这个版本", self.pre("--stage", "main").stdout)

    def test_unknown_or_unversioned_lib(self):
        self.manifest["libs"] = ["tracker/v9", "tracker", "../x/v1"]
        self.ready()
        out = self.pre("--stage", "main").stdout
        self.assertIn("公共库没有 tracker/v9", out)
        self.assertEqual(out.count("libs 要写成"), 2)

    def test_bad_pattern_not_published(self):
        r = self.publish("feat.setIndex('c', 'k', 0)\n" + self.CODE)
        self.assertEqual(r.returncode, 1)

    def test_taint_version_finds_users(self):
        self.publish()
        user = self.make_run("user_run", {}, {"libs": ["tracker/v1"]})
        self.make_run("other_run", {}, {"libs": ["tracker/v2"]})
        r = run("taint", self.dir / "code" / "tracker" / "v1", "--reason", "bug", "--root", self.dir)
        self.assertIn(user.name, r.stdout)
        self.assertNotIn("other_run", r.stdout)

    def test_taint_finds_undeclared_copies_by_hash(self):
        bad = self.make_run("bad_run", m1lib__py=self.CODE)
        self.make_run("copied_run", my_lib__py=self.CODE)
        self.make_run("clean_run", my_lib__py=self.CODE + "# 改过\n")
        r = run("taint", bad / "m1lib.py", "--reason", "bug", "--root", self.dir)
        self.assertEqual(r.returncode, 1)
        self.assertIn("copied_run", r.stdout)
        self.assertNotIn("clean_run", r.stdout)


class CrossRun(V2):
    def test_undeclared_read_noted_then_strict(self):
        self.make_run("M3h_low_vc_verify")
        (self.run_dir / "drv.py").write_text("# see M3h_low_vc_verify\n\"\"\"from\nM3h_low_vc_verify\"\"\"\nP = '../M3h_low_vc_verify/cases'\n", encoding="utf-8")
        self.ready()
        r = self.pre("--stage", "main")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.count("用到了 M3h_low_vc_verify"), 1)      # 注释里的不算
        (self.dir / "simguard.project.json").write_text('{"strict_cross_run": true}', encoding="utf-8")
        self.assertEqual(self.pre("--stage", "main").returncode, 1)
        self.amend_manifest(reads=[{"path": "../M3h_low_vc_verify", "why": "回归对照"}])
        self.assertEqual(self.pre("--stage", "main").returncode, 0)


if __name__ == "__main__":
    unittest.main()
