import os
import sys
import threading
from dataclasses import replace
from typing import TYPE_CHECKING

from network_line import DistantNetwork
from serving import outside_world

from cambista.config import load_config
from cambista.main import create_app, memory_networks, stop_this_process

if TYPE_CHECKING:
    from fastapi import FastAPI


def stop_when_told() -> None:
    sys.stdin.readline()
    stop_this_process()


def create() -> FastAPI:
    port = int(os.environ["NETWORK_LINE_PORT"])
    networks = {asset: DistantNetwork(asset, network, port) for asset, network in memory_networks().items()}
    config = replace(load_config(os.environ), network_loop_seconds=0.05, network_timeout_seconds=60)
    threading.Thread(target=stop_when_told, daemon=True).start()

    return create_app(config, replace(outside_world(), networks=networks))
