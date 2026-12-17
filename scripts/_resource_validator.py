"""Resource validation: read-only probes of provisioned Azure resources."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

try:
    from ._common import BASE_NAME, RG_NAME, ROOT, SHARED_ACR_NAME, SUBSCRIPTION_ID
    from ._log import error, info, init_command_log, run, step, success
    from ._validate_probes import (
        AcrProbe,
        ApiProbe,
        BffProbe,
        ContainerAppProbe,
        FunctionAppProbe,
        WebProbe,
    )
except ImportError:
    from _common import BASE_NAME, RG_NAME, ROOT, SHARED_ACR_NAME, SUBSCRIPTION_ID
    from _log import (
        error,
        info,
        init_command_log,
        run,
        step,
        success,
    )
    from _validate_probes import (
        AcrProbe,
        ApiProbe,
        BffProbe,
        ContainerAppProbe,
        FunctionAppProbe,
        WebProbe,
    )

OUTPUTS_FILE = ROOT / ".provision-outputs.json"


class ResourceValidator:
    def __init__(self) -> None:
        try:
            import _common as _c

            global BASE_NAME, RG_NAME, SHARED_ACR_NAME, SUBSCRIPTION_ID
            BASE_NAME = _c.BASE_NAME
            RG_NAME = _c.RG_NAME
            SHARED_ACR_NAME = _c.SHARED_ACR_NAME
            SUBSCRIPTION_ID = _c.SUBSCRIPTION_ID
        except Exception:
            pass
        self.outputs_file = OUTPUTS_FILE
        self.failures = 0
        self.skips = 0
        self._probes = None

    def outputs_get(self, path: str) -> str:
        if not self.outputs_file.is_file():
            return ""
        try:
            data = json.loads(self.outputs_file.read_text())
        except json.JSONDecodeError:
            return ""
        cur = data
        for part in path.strip(".").split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return ""
        return "" if cur is None else str(cur)

    def _build_probes(self) -> list:
        fn_app = self.outputs_get(".functions.functionAppName")
        bff_app = self.outputs_get(".bff.functionAppName")
        ca_app = self.outputs_get(".containerapp.appName")
        fqdn = self.outputs_get(".containerapp.fqdn")
        bff_fqdn = self.outputs_get(".bff.functionAppFqdn")
        web_url = self.outputs_get(".containerapp.webAppUrl")
        return [
            FunctionAppProbe(fn_app, RG_NAME),
            FunctionAppProbe(bff_app, RG_NAME),
            ContainerAppProbe(ca_app, RG_NAME),
            AcrProbe(SHARED_ACR_NAME),
            ApiProbe(fqdn),
            BffProbe(bff_fqdn),
            WebProbe(web_url),
        ]

    def run(self) -> int:
        init_command_log("validate-resources")
        run("az", "account", "set", "--subscription", SUBSCRIPTION_ID)

        # provisioning state
        r = subprocess.run(  # NOSONAR
            [
                "az",
                "group",
                "list",
                "--query",
                f"[?starts_with(name, 'rg-{BASE_NAME}-')].name",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
        )
        groups = [g for g in (r.stdout or "").splitlines() if g.strip()]
        if not groups:
            success("Provisioning state: no resource groups found (nothing deployed yet).")
        else:
            check_bin = str(Path(__file__).resolve().parent / "check")
            for g in groups:
                rr = subprocess.run(
                    [check_bin, "--rg", g], capture_output=True, text=True
                )  # NOSONAR
                rc = rr.returncode
                if rc == 0:
                    info(f"Resource group {g}: absent.")
                    self.skips += 1
                elif rc == 2:
                    success(f"Resource group {g}: all Succeeded.")
                else:
                    error(f"Resource group {g}: not all Succeeded.")
                    self.failures += 1

        for probe in self._build_probes():
            f, s = probe.run()
            self.failures += f
            self.skips += s

        step("Summary")
        info(f"Skipped (not yet provisioned): {self.skips}")
        if self.failures == 0:
            success("All checks passed.")
        else:
            error(f"{self.failures} check(s) FAILED.")
        return 1 if self.failures else 0
