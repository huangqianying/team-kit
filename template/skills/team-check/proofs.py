"""核对显式提供的本机原件。职责仅限文件完整性和已声明的输入、判据、范围。"""
import hashlib
from pathlib import Path


class Evidence:
    def __init__(self, root):
        self.root = Path(root).resolve() if root else None
        self.cache = {}

    def matches(self, row, field="evidence", digest="native_sha256"):
        if not self.root or not isinstance(row.get(field), str):
            return False
        name = row[field].split("#", 1)[0]
        try:
            path = (self.root / name).resolve()
            if self.root not in path.parents or not path.is_file() or not path.stat().st_size:
                return False
            if path not in self.cache:
                sha = hashlib.sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1048576), b""):
                        sha.update(chunk)
                self.cache[path] = sha.hexdigest()
            return self.cache[path] == row.get(digest)
        except (OSError, RuntimeError, ValueError):
            return False


def same_criteria(a, b):
    return all(a.get(k) == b.get(k) for k in ("criteria", "threshold", "when", "load", "environment"))


def original(a, b, evidence):
    return (all(a.get(k) == b.get(k) for k in ("candidate", "evidence", "native_sha256"))
            and same_criteria(a, b) and evidence.matches(a))


def independent(gate, old, source, doc, evidence):
    """另一套件可以失败。被引用的全部套件必须独立完整且原件可读。"""
    if not original(gate, old, evidence):
        return "门禁原件或适用判据不符"
    if not all(evidence.matches(r, "input_file", "input_sha256") for r in (gate, old)):
        return "输入清单原件缺失或摘要不符"
    suites = old.get("suites")
    if (not isinstance(suites, list) or not suites or suites != gate.get("suites")
            or not all(isinstance(s, list) and len(s) == 2 and s[0] in ("se", "qa")
                       and isinstance(s[1], str) and s[1] for s in suites)):
        return "缺少独立套件范围或范围改变"
    for suite in suites:
        items = [r for r in source["cases"] if list(r["key"][:2]) == suite]
        if any(c["key"][:2] == suite and (c.get("cross") or c.get("affected") or c.get("fresh")
                                         or c.get("must_run")) for c in doc["cases"]):
            return "套件含本轮强制实跑项"
        targets = {tuple(c["key"]) for c in doc["cases"] if c["key"][:2] == suite
                   and c.get("history", "active") == "active"}
        if not targets or {tuple(c["key"]) for c in items} != targets:
            return "套件用例库缺项或变化"
        for item in items:
            if (not item["runs"] or item["reuse"] or not item["plan"]
                    or item["plan"].get("history", "active") != "active"
                    or any(r["status"] != "pass" or not evidence.matches(r) for r in item["runs"])
                    or any(r.get("kind") not in ("init", "retry") for r in item["runs"][1:])):
                return "套件中有缺测、未通过、重复或无效原件"
    return None


def resolution_error(row, failure, proof, source, batch, evidence):
    if not row:
        return "缺逐项处置"
    if row.get("batch") != batch or row.get("source_sha256") != source["sha256"]:
        return "批次或来源清单摘要不符"
    if not proof or proof["candidate"] != row["target"] or row["retest"] != proof["evidence"]:
        return "复验候选、结果或原件指针不符"
    if row["target"] == row["source"] or row["failure"] == row["retest"]:
        return "同候选重试不能代替修复，须另核异常"
    if not same_criteria(failure, proof) or row["criteria"] != failure.get("criteria"):
        return "复验判据或阈值不符"
    if not evidence.matches(failure) or not evidence.matches(proof):
        return "首败或复验原件缺失、摘要不符"
    return None
