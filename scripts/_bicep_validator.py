"""Bicep validation: compile every Bicep file under infra/."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

try:
    from ._common import ROOT
    from ._log import error, log_vars, run_capture
except ImportError:
    from _common import ROOT
    from _log import error, log_vars, run_capture


class BicepValidator:
    def __init__(self, outdir: str = "build/bicep", skip_params: bool = False) -> None:
        self.outdir = Path(outdir)
        if not self.outdir.is_absolute():
            self.outdir = ROOT / self.outdir
        self.skip_params = skip_params
        self.root = ROOT
        self.failures = 0
        self.count = 0

    def _select_compiler(self, mode: str) -> str | None:
        if mode == "auto":
            if run_capture("which", "az", report_failure=False).returncode == 0:
                mode = "az"
            elif run_capture("which", "bicep", report_failure=False).returncode == 0:
                mode = "bicep"
            else:
                error("Neither 'az' nor 'bicep' is on PATH.")
                return None
        if mode not in ("az", "bicep"):
            error(f"Unknown BICEP_MODE: {mode}")
            return None
        return mode

    @staticmethod
    def _warning_text(*outputs: str) -> str:
        lines = []
        for out in outputs:
            if not out:
                continue
            for line in str(out).splitlines():
                if "warning" in line.lower():
                    lines.append(line.strip())
        return "\n".join(lines)

    @staticmethod
    def _run_bicep(mode: str, bicep_file: Path) -> subprocess.CompletedProcess:
        if mode == "az":
            return run_capture(
                "az",
                "bicep",
                "build",
                "--file",
                str(bicep_file),
                "--stdout",
                report_failure=False,
            )
        return run_capture(
            "bicep",
            "build",
            str(bicep_file),
            "--stdout",
            report_failure=False,
        )

    @staticmethod
    def _run_bicep_params(mode: str, param_file: Path) -> subprocess.CompletedProcess:
        if mode == "bicep":
            return run_capture(
                "bicep",
                "build-params",
                str(param_file),
                "--stdout",
                report_failure=False,
            )
        return run_capture(
            "az",
            "bicep",
            "build-params",
            "--file",
            str(param_file),
            "--stdout",
            report_failure=False,
        )

    def _build_one_bicep(self, bicep_file: Path, mode: str) -> bool:
        rel = bicep_file.relative_to(self.root)
        try:
            from ._log import endgroup, group, success
        except ImportError:
            from _log import endgroup, group, success
        group(f"build {rel}")
        out = (self.outdir / rel).with_suffix(".json")
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = self._run_bicep(mode, bicep_file)
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
            warnings = self._warning_text(r.stderr, r.stdout)
            if warnings:
                raise RuntimeError(warnings)
            out.write_text(r.stdout)
            success(f"ok {rel}")
            ok = True
        except Exception as exc:
            try:
                from ._log import error
            except ImportError:
                from _log import error
            error(f"build failed: {rel}")
            if str(exc).strip():
                error(str(exc).strip())
            ok = False
        endgroup()
        return ok

    def _build_one_param(self, param_file: Path, mode: str) -> bool:
        rel = param_file.relative_to(self.root)
        try:
            from ._log import endgroup, group, success
        except ImportError:
            from _log import endgroup, group, success
        group(f"build-params {rel}")
        out = (self.outdir / rel).with_suffix(".parameters.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = self._run_bicep_params(mode, param_file)
            if r.returncode != 0:
                raise RuntimeError(r.stderr)
            warnings = self._warning_text(r.stderr, r.stdout)
            if warnings:
                raise RuntimeError(warnings)
            out.write_text(r.stdout)
            success(f"ok {rel}")
            ok = True
        except Exception as exc:
            try:
                from ._log import error
            except ImportError:
                from _log import error
            error(f"build-params failed: {rel}")
            if str(exc).strip():
                error(str(exc).strip())
            ok = False
        endgroup()
        return ok

    def _compile_bicep_files(self, mode: str) -> None:
        for f in sorted((self.root / "infra").rglob("*.bicep")):
            self.count += 1
            if not self._build_one_bicep(f, mode):
                self.failures += 1

    def _compile_param_files(self, mode: str) -> None:
        for f in sorted((self.root / "infra").rglob("*.bicepparam")):
            self.count += 1
            if not self._build_one_param(f, mode):
                self.failures += 1

    def run(self) -> int:
        try:
            from ._log import init_command_log, step
        except ImportError:
            from _log import init_command_log, step
        init_command_log("validate-bicep")
        mode = self._select_compiler(os.environ.get("BICEP_MODE", "auto"))
        if mode is None:
            return 1
        try:
            from ._log import info
        except ImportError:
            from _log import info
        info(f"Compiler: {mode}")
        info(f"Output: {self.outdir}")

        self._compile_bicep_files(mode)
        if not self.skip_params:
            self._compile_param_files(mode)

        step("Summary")
        log_vars(
            "Compiler=" + mode,
            f"Files={self.count}",
            f"Failed={self.failures}",
            "Output=" + str(self.outdir),
        )
        if self.failures > 0:
            try:
                from ._log import error
            except ImportError:
                from _log import error
            error(f"{self.failures} of {self.count} file(s) failed to build.")
            return 1
        try:
            from ._log import success
        except ImportError:
            from _log import success
        success(f"All {self.count} file(s) compiled cleanly.")
        return 0
