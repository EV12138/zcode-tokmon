#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上下文窗口来源单测：模型配置优先、provider 精确匹配、插件覆盖、内置目录兜底。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "zcode-token-monitor"))
import agent  # noqa: E402


CONFIG = {
    "provider": {
        "prov-a": {
            "models": {
                # legacy provider 目录：1M
                "deepseek-flash": {"limit": {"context": 1048576}},
                "shared-model": {"limit": {"context": 300000}},
            }
        },
        "prov-b": {
            "models": {
                "shared-model": {"limit": {"context": 1000000}},
            }
        },
    }
}

RULES = {
    "config": {
        "modelConfigRules": {
            "providerModelRules": [
                # 模型设置界面的当前值：300k，应覆盖 legacy 的 1M
                {"providerId": "prov-a", "modelId": "deepseek-flash",
                 "config": {"properties": {"contextWindow": 300000}}},
                {"providerId": "prov-b", "modelId": "rule-only",
                 "config": {"properties": {"contextWindow": 262144}}},
            ]
        }
    }
}

# 与 ZCode zcode-builtin.json 同结构：只保留 modelRules 里的 modelMatch + contextWindow
BUILTIN = {
    "schemaVersion": 1,
    "revision": 53,
    "config": {
        "modelConfigRules": {
            "modelRules": [
                {"modelMatch": ".*", "config": {"properties": {"contextWindow": 1000000}}},
                {"modelMatch": r".*glm-5\.4.*", "config": {"properties": {"contextWindow": 500000}}},
                {"modelMatch": r".*k3-256k.*", "config": {"properties": {"contextWindow": 262144}}},
                # 没有 contextWindow 的规则不能产生窗口
                {"modelMatch": ".*no-window.*", "config": {"enabled": True}},
            ],
        }
    },
}


class ModelContextTest(unittest.TestCase):
    def setUp(self):
        self.catalog = agent.build_model_context_catalog(CONFIG, RULES, BUILTIN)

    def test_model_rule_wins_over_legacy_provider(self):
        self.assertEqual(
            agent.resolve_model_context("deepseek-flash", "prov-a", self.catalog), 300000)

    def test_provider_scoped_models_do_not_mix(self):
        self.assertEqual(
            agent.resolve_model_context("shared-model", "prov-a", self.catalog), 300000)
        self.assertEqual(
            agent.resolve_model_context("shared-model", "prov-b", self.catalog), 1000000)

    def test_rules_are_fallback(self):
        self.assertEqual(
            agent.resolve_model_context("rule-only", "prov-b", self.catalog), 262144)

    def test_unknown_uses_builtin_catchall(self):
        # ZCode 内置目录的 .* 兜底是 1M（与 ZCode 模型设置默认值一致）
        self.assertEqual(
            agent.resolve_model_context_ex("nope", "prov-a", self.catalog),
            (1000000, "zcode-builtin"))

    def test_no_builtin_catalog_unknown_returns_zero(self):
        empty = agent.build_model_context_catalog(CONFIG, RULES, None)
        self.assertEqual(agent.resolve_model_context("nope", "prov-a", empty), 0)

    def test_builtin_fallback_when_personal_rule_pruned(self):
        # 模型设置改成与内置值一致后，ZCode 会删掉个人规则 → 回退到内置目录
        self.assertEqual(
            agent.resolve_model_context_ex("GLM-5.4", "prov-a", self.catalog),
            (500000, "zcode-builtin"))

    def test_builtin_fullmatch_case_insensitive(self):
        for mid in ("GLM-5.4", "glm-5.4", "Glm-5.4", "foo/GLM-5.4", "xglm-5.4"):
            self.assertEqual(agent.resolve_model_context(mid, "prov-a", self.catalog), 500000)

    def test_builtin_personal_rule_still_wins(self):
        rules = {"config": {"modelConfigRules": {"providerModelRules": [
            {"providerId": "prov-a", "modelId": "GLM-5.4",
             "config": {"properties": {"contextWindow": 1000000}}}]}}}
        cat = agent.build_model_context_catalog(None, rules, BUILTIN)
        self.assertEqual(
            agent.resolve_model_context_ex("GLM-5.4", "prov-a", cat),
            (1000000, "zcode-rules"))

    def test_plugin_override_exact_and_substring(self):
        self.assertEqual(
            agent.resolve_model_context("deepseek-flash", "prov-a", self.catalog,
                                        {"deepseek-flash": 131072}), 131072)
        self.assertEqual(
            agent.resolve_model_context("deepseek-flash", "prov-a", self.catalog,
                                        {"deepseek": 65536}), 65536)
        self.assertEqual(
            agent.resolve_model_context("GLM-5.4", "prov-a", self.catalog,
                                        {"GLM-5.4": 300000}), 300000)

    def test_user_default_only_when_unknown(self):
        # 用户默认值覆盖内置 .* 兜底，但不覆盖具体模型规则（个人规则或内置正则）
        self.assertEqual(
            agent.resolve_model_context("nope", "prov-a", self.catalog, {}, 200000), 200000)
        self.assertEqual(
            agent.resolve_model_context("deepseek-flash", "prov-a", self.catalog, {}, 200000), 300000)
        self.assertEqual(
            agent.resolve_model_context("GLM-5.4", "prov-a", self.catalog, {}, 200000), 500000)

    def test_source_labels(self):
        self.assertEqual(
            agent.resolve_model_context_ex("deepseek-flash", "prov-a", self.catalog)[1],
            "zcode-rules")
        self.assertEqual(
            agent.resolve_model_context_ex("shared-model", "prov-a", self.catalog)[1],
            "zcode-config")
        self.assertEqual(
            agent.resolve_model_context_ex("rule-only", "prov-b", self.catalog)[1],
            "zcode-rules")
        self.assertEqual(
            agent.resolve_model_context_ex("GLM-5.4", "prov-a", self.catalog)[1],
            "zcode-builtin")
        self.assertEqual(
            agent.resolve_model_context_ex("deepseek-flash", "prov-a", self.catalog,
                                           {"deepseek-flash": 1})[1],
            "plugin-config")

    def test_attach_windows_to_snapshot(self):
        snap = {
            "current": {"model": "deepseek-flash", "provider": "prov-a"},
            "sessions": [{"model": "shared-model", "provider": "prov-b"}],
            "sidStats": {"s": {"model": "unknown-model", "provider": "prov-a"}},
        }
        agent.attach_context_windows(snap, self.catalog)
        self.assertEqual(snap["current"]["contextWindow"], 300000)
        self.assertEqual(snap["sessions"][0]["contextWindow"], 1000000)
        self.assertEqual(snap["sidStats"]["s"]["contextWindow"], 1000000)

    def test_builtin_path_picks_highest_revision(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p52 = os.path.join(tmp, "rev52.json")
            p53 = os.path.join(tmp, "rev53.json")
            for path, rev in ((p52, 52), (p53, 53)):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"revision": rev}, f)
            with mock.patch.object(agent, "BUILTIN_CATALOG_PATHS", []), \
                    mock.patch.object(agent, "BUILTIN_RUNTIME_GLOB", os.path.join(tmp, "*.json")):
                agent._BUILTIN_PATH_CACHE.update({"ts": 0, "path": None})
                try:
                    self.assertEqual(agent._builtin_catalog_path(), p53)
                finally:
                    agent._BUILTIN_PATH_CACHE.update({"ts": 0, "path": None})

    def test_malformed_builtin_never_raises(self):
        for junk in (None, "junk", [], 7, {"config": "x"}, {"config": []},
                     {"config": {"modelConfigRules": "x"}},
                     {"config": {"modelConfigRules": {"modelRules": 5}}}):
            cat = agent.build_model_context_catalog(CONFIG, RULES, junk)
            self.assertEqual(cat["patterns"], [])
        cat = agent.build_model_context_catalog(None, None, {"config": {"modelConfigRules": {
            "modelRules": [
                {"modelMatch": ".*", "config": {"properties": {"contextWindow": "abc"}}},
                {"modelMatch": "x", "config": {"properties": {"contextWindow": 5}}},
                {"modelMatch": "y"},
                "nope",
                {"modelMatch": 3, "config": {"properties": {"contextWindow": 7}}},
                {"modelMatch": "", "config": {"properties": {"contextWindow": 7}}},
                {"modelMatch": "(", "config": {"properties": {"contextWindow": 9}}},
                {"modelMatch": "z", "config": "x"},
            ]
        }}})
        self.assertEqual(cat["patterns"], [("x", 5), ("(", 9)])
        # 非法正则被跳过，其余正常匹配
        self.assertEqual(agent.resolve_model_context("x", "", cat), 5)
        self.assertEqual(agent.resolve_model_context("other", "", cat), 0)


if __name__ == "__main__":
    unittest.main()
