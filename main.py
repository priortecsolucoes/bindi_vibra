"""Orquestrador do bot de coleta de pedidos do Canal de Negócios Vibra.
Pipeline FrameworkRE: INIT -> GET_DATA -> PROCESS -> END, repetido a cada
SCHEDULE_INTERVAL_MINUTES (0 = executa uma vez e encerra) ou assim que alguém clica em
"Executar agora" no Portal Bindi Log (pedido consultado a cada RUN_REQUEST_POLL_SECONDS)."""

import os
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests
from dotenv import load_dotenv

from Framework import EndModule, GetDataModule, InitModule, ProcessModule
from Framework.RPAFrameworkException import RPAFrameworkException
from Log.LogModule import LogModule
from Utils.AgentMonitor import monitored_run
from Utils.PortalClient import claim_run_request

AGENT_CODE = "vibra_monitor"
AGENT_NAME = "Vibra · monitoramento de pedidos"


@dataclass
class Schedule:
    interval_minutes: float
    poll_seconds: float
    request_timeout_seconds: float
    error_wait_seconds: float


def run() -> None:
    with monitored_run(AGENT_CODE, AGENT_NAME):
        _run_pipeline()


def _run_pipeline() -> None:
    log_module = None
    try:
        config = InitModule.initialize()
        pending_items = GetDataModule.get_data(config)
        log_module = LogModule()
        ProcessModule.process_items(pending_items, config, log_module)
    except RPAFrameworkException as exc:
        print(f"[ERRO Framework] {exc}")
    finally:
        EndModule.finalize(log_module)


def _read_number(name: str, default: float, allow_zero: bool = False) -> float:
    raw_value = os.environ.get(name, "").strip()
    try:
        value = float(raw_value.replace(",", ".")) if raw_value else default
    except ValueError as exc:
        raise RPAFrameworkException(f"{name} deve ser um número; valor recebido: {raw_value!r}") from exc
    if not 0 <= value < float("inf") or (value == 0 and not allow_zero):
        raise RPAFrameworkException(f"{name} deve ser maior que zero; valor recebido: {raw_value!r}")
    return value


def _read_schedule() -> Schedule:
    return Schedule(
        interval_minutes=_read_number("SCHEDULE_INTERVAL_MINUTES", 5, allow_zero=True),
        poll_seconds=_read_number("RUN_REQUEST_POLL_SECONDS", 1),
        request_timeout_seconds=_read_number("RUN_REQUEST_TIMEOUT_SECONDS", 10),
        error_wait_seconds=_read_number("RUN_REQUEST_ERROR_WAIT_SECONDS", 30),
    )


def _wait_next_cycle(next_run: datetime, schedule: Schedule) -> None:
    """Volta no horário do próximo ciclo ou quando o portal pedir uma execução."""
    base_url = os.environ.get("PORTAL_API_URL", "").strip()
    token = os.environ.get("PORTAL_API_TOKEN", "").strip()
    portal_failed = False
    with requests.Session() as session:
        # Consulta antes de olhar o horário: com ciclos mais longos que o intervalo, o
        # pedido do portal nunca seria lido.
        while True:
            pause_seconds = schedule.poll_seconds
            try:
                if claim_run_request(session, base_url, token, AGENT_CODE, schedule.request_timeout_seconds):
                    print("[INFO] Execução pedida no Portal Bindi Log (\"Executar agora\").")
                    return
                if portal_failed:
                    print("[OK] Consulta de pedidos de execução ao portal restabelecida.")
                portal_failed = False
            except RuntimeError as exc:
                if not portal_failed:
                    print(f"[AVISO] {exc} O agendamento continua; nova consulta a cada {schedule.error_wait_seconds:g}s.")
                portal_failed = True
                pause_seconds = schedule.error_wait_seconds
            remaining_seconds = (next_run - datetime.now()).total_seconds()
            if remaining_seconds <= 0:
                return
            time.sleep(min(pause_seconds, remaining_seconds))


def main() -> None:
    load_dotenv()
    try:
        schedule = _read_schedule()
    except RPAFrameworkException as exc:
        print(f"[ERRO Framework] {exc}")
        sys.exit(1)

    if schedule.interval_minutes == 0:
        run()
        return

    # O AgentMonitor informa este intervalo ao portal e não conhece o padrão daqui.
    os.environ["SCHEDULE_INTERVAL_MINUTES"] = f"{schedule.interval_minutes:g}"
    print(
        f"[INFO] Agendamento ativo: executando a cada {schedule.interval_minutes:g} min ou pelo botão do portal "
        f"(consulta a cada {schedule.poll_seconds:g}s). Ctrl+C para parar."
    )
    cycle = 0
    try:
        while True:
            cycle += 1
            started_at = datetime.now()
            print("=" * 55)
            print(f"[INFO] Ciclo {cycle} iniciado em {started_at:%d/%m/%Y %H:%M:%S}")
            try:
                run()
            except Exception as exc:  # noqa: BLE001 - um ciclo com erro inesperado não pode matar o agendamento
                print(f"[ERRO] Ciclo {cycle} interrompido por erro inesperado: {type(exc).__name__}: {exc}")
                print(f"[INFO] Detalhes técnicos do erro:\n{traceback.format_exc()}")

            next_run = started_at + timedelta(minutes=schedule.interval_minutes)
            print(f"[INFO] Próximo ciclo às {max(next_run, datetime.now()):%H:%M:%S}.")
            _wait_next_cycle(next_run, schedule)
    except KeyboardInterrupt:
        print("\n[INFO] Agendamento interrompido pelo usuário (Ctrl+C).")


if __name__ == "__main__":
    main()
