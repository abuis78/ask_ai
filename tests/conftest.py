# File: tests/conftest.py
#
# Copyright 2026 Andreas Buis
#
# The connector imports `phantom`, which only exists on a SOAR host. These stubs
# make the SOAR plumbing importable off-box so the telemetry integration can be
# tested without SOAR. The engine (ask_ai_utils.py) needs no stubs.

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class StubActionResult:
    def __init__(self, param=None):
        self._param = dict(param or {})
        self._data = []
        self._summary = {}
        self._status = None
        self._message = ""

    def add_data(self, data):
        self._data.append(data)
        return data

    def update_summary(self, summary):
        self._summary.update(summary)
        return self._summary

    def set_status(self, status, message=None, exception=None):
        self._status = status
        if message is not None:
            self._message = str(message)
        return status

    def get_data(self):
        return self._data

    def get_summary(self):
        return self._summary

    def get_status(self):
        return self._status

    def get_message(self):
        return self._message

    def get_param(self):
        return self._param


class StubBaseConnector:
    def __init__(self):
        self._test_config = {}
        self._test_container_id = 117
        self._test_action = "ask_ai"
        self.action_results = []
        self.progress = []

    def get_config(self):
        return self._test_config

    def get_action_identifier(self):
        return self._test_action

    def get_container_id(self):
        return self._test_container_id

    def save_progress(self, message, *args):
        self.progress.append(str(message))

    def add_action_result(self, action_result):
        self.action_results.append(action_result)
        return action_result

    def set_status(self, status, message=None):
        return status

    def load_state(self):
        return {}

    def save_state(self, state):
        return True


def _install_phantom_stubs():
    phantom_pkg = types.ModuleType("phantom")
    phantom_pkg.__path__ = []

    app_mod = types.ModuleType("phantom.app")
    app_mod.APP_SUCCESS = True
    app_mod.APP_ERROR = False

    ar_mod = types.ModuleType("phantom.action_result")
    ar_mod.ActionResult = StubActionResult

    bc_mod = types.ModuleType("phantom.base_connector")
    bc_mod.BaseConnector = StubBaseConnector

    phantom_pkg.app = app_mod
    phantom_pkg.action_result = ar_mod
    phantom_pkg.base_connector = bc_mod

    sys.modules["phantom"] = phantom_pkg
    sys.modules["phantom.app"] = app_mod
    sys.modules["phantom.action_result"] = ar_mod
    sys.modules["phantom.base_connector"] = bc_mod


_install_phantom_stubs()
