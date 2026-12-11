"""Find the physical Windows adapter used for local-network access."""
from ipaddress import IPv4Interface, IPv4Network
import json
import logging
import os
from pathlib import Path
import subprocess


_PRIVATE_NETWORKS = tuple(IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_QUERY = """
$ErrorActionPreference = 'Stop'
$result = @(
    Get-NetIPConfiguration | ForEach-Object {
        $adapter = $_
        if ($adapter.NetAdapter.HardwareInterface -and -not $adapter.NetAdapter.Virtual -and
            $adapter.NetAdapter.Status -eq 'Up') {
            foreach ($ip in $adapter.IPv4Address) {
                if ($ip.AddressState -eq 'Preferred' -and -not $ip.SkipAsSource) {
                    [PSCustomObject]@{
                        ip = $ip.IPAddress
                        prefix = $ip.PrefixLength
                        gateway = [bool]$adapter.IPv4DefaultGateway
                        metric = $adapter.NetIPv4Interface.InterfaceMetric
                        index = $adapter.InterfaceIndex
                    }
                }
            }
        }
    }
)
ConvertTo-Json -InputObject $result -Compress
"""


def select_interface(candidates, host=None):
    """Pick a private IPv4 address, preferring a physical adapter with a gateway."""
    ranked = []
    for candidate in candidates:
        try:
            interface = IPv4Interface(f"{candidate['ip']}/{candidate['prefix']}")
            metric = int(candidate["metric"]) if candidate.get("metric") is not None else 2**31
            index = int(candidate["index"])
        except (KeyError, TypeError, ValueError):
            continue
        if not any(interface.network.subnet_of(net) for net in _PRIVATE_NETWORKS):
            continue
        if host not in (None, "0.0.0.0", str(interface.ip)):
            continue
        ranked.append((not candidate.get("gateway"), metric, index, interface))
    return min(ranked)[-1] if ranked else None


def detect_interface(host=None):
    if os.name != "nt":
        return None
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _QUERY],
            capture_output=True, encoding="ascii", errors="replace", timeout=8, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return select_interface(json.loads(result.stdout), host)
    except (OSError, subprocess.SubprocessError, TypeError, ValueError) as error:
        logging.getLogger(__name__).debug("检测局域网地址失败: %s", error)
        return None
