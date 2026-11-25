"""PROCESS — confere a autorização dos itens pendentes na Lista de Remessas da tela
Programação FOB > Cadastrar do Canal de Negócios Vibra (a tela 'Meus pedidos' não
mostra todos os postos). Um login só (VIBRA_USUARIO, unidade VIBRA_UNIDADE, a mesma
do projeto Bindi - Cadastro): para cada posto com itens pendentes seleciona o Pool
dele e procura o nº do pedido (coluna Ordem) + produto na lista. Achou = autorizado
(volume = soma das linhas); não achou = ainda não autorizado (nada é reportado).
Erro num posto não interrompe os demais."""

import os
import re
import unicodedata
from typing import Dict, List, Optional

from Automation.VibraPortal import (
    OrderItem,
    Shipment,
    go_home,
    list_pools,
    login,
    open_fob_registration,
    read_shipments,
    select_company,
    select_pool,
)
from Framework.InitModule import BotConfig
from Log.LogModule import LogModule
from Utils.DriverFactory import create_driver, load_cookies, save_cookies
from Utils.PortalClient import report_item_situations

COOKIES_PATH = "vibra_cookies_remessas.json"
PROFILE_SUBDIR = "lista_remessas"
QTY_EPSILON_LITERS = 1.0
AUTHORIZED_STATUS = "autorizado"

SITUATION_TOTAL = "AUTORIZADO TOTAL"
SITUATION_PARTIAL = "AUTORIZADO PARCIAL"
SITUATION_NOT_AUTHORIZED = "NAO AUTORIZADO (fora da Lista de Remessas)"
SITUATION_KEPT = "AUTORIZADO (mantido - parte já programada)"
LIST_STATUS = "Lista de Remessas"

# Palavras que não ajudam a identificar o posto pelo nome no Pool.
NAME_STOPWORDS = {
    "POSTO", "POSTOS", "LTDA", "ME", "EPP", "EIRELI", "SA", "S", "A", "DE", "DA", "DO", "DAS", "DOS", "E",
    "COMERCIO", "COMBUSTIVEIS", "COMBUSTIVEL", "DERIVADOS", "PETROLEO", "AUTO", "REDE", "P",
}
MIN_NAME_SCORE = 0.6


def process_items(pending_items: List[dict], config: BotConfig, log_module: LogModule) -> None:
    # Sem item pendente não há o que checar - abrir o navegador (e disparar
    # mais um código de 2FA por e-mail) seria execução desperdiçada.
    if not pending_items:
        print("[INFO] Nenhum item pendente no Portal Bindi Log - não abrindo o navegador.")
        return

    items_by_station: Dict[int, List[dict]] = {}
    for item in pending_items:
        items_by_station.setdefault(item["stationId"], []).append(item)

    driver = create_driver(
        headless=config.headless,
        user_data_dir=os.path.join(config.chrome_user_data_dir, PROFILE_SUBDIR),
        profile_directory=config.chrome_profile_directory,
        user_agent=config.chrome_user_agent,
        window_size=config.chrome_window_size,
        chrome_binary_path=config.chrome_binary_path,
    )
    logged_in = False
    to_report: List[dict] = []
    try:
        load_cookies(driver, COOKIES_PATH)
        login(
            driver,
            config.default_username,
            config.default_password,
            config.mfa_wait_seconds,
            lambda: None,  # login de cadastro não é de uma unidade: sem token informado no portal
            token_api_url=config.token_api_url,
            token_api_token=config.token_api_token,
            token_timeout_seconds=config.token_timeout_seconds,
        )
        logged_in = True
        save_cookies(driver, COOKIES_PATH)
        go_home(driver)
        select_company(driver, config.company)
        open_fob_registration(driver)

        pools = list_pools(driver)
        print(f"[OK] {len(pools)} posto(s) no Pool da Programação FOB.")
        shipments_by_pool: Dict[str, List[Shipment]] = {}

        for station_id, station_items in items_by_station.items():
            print("=" * 55)
            station_label = station_items[0].get("stationName") or f"id {station_id}"
            print(f"[INFO] Unidade {station_label}: {len(station_items)} item(ns) pendente(s).")
            try:
                to_report.extend(_check_station(driver, station_items, pools, shipments_by_pool, log_module))
            except Exception as exc:  # noqa: BLE001 - erro num posto não pode parar os demais
                print(f"[ERRO] Falha ao conferir a unidade {station_label}: {exc}")
    finally:
        # Só com login confirmado: cookies de uma tentativa falha sobrescreveriam uma sessão boa.
        if logged_in:
            save_cookies(driver, COOKIES_PATH)
        try:
            driver.quit()
        except Exception as exc:  # noqa: BLE001 - falha ao encerrar não pode mascarar um erro anterior
            print(f"[AVISO] Falha ao encerrar o Chrome (ignorado): {exc}")

    _report_situations(to_report, config)


def _check_station(
    driver, station_items: List[dict], pools: List[str], shipments_by_pool: Dict[str, List[Shipment]], log_module: LogModule
) -> List[dict]:
    """Seleciona o Pool do posto e confere cada item. Se o posto não for achado no
    Pool (nem por CNPJ nem por nome), procura os pedidos em todos os Pools."""
    pool = _find_pool(station_items[0], pools)
    if pool:
        print(f"[INFO] Pool: {pool}")
        candidate_pools = [pool]
    else:
        print(
            f"[AVISO] Posto '{station_items[0].get('stationName')}' (CNPJ {station_items[0].get('stationTaxId') or '-'}) "
            "não identificado no Pool - procurando os pedidos em todos os postos."
        )
        candidate_pools = pools

    shipments: List[Shipment] = []
    wanted_orders = {_digits(item["distributorOrderNumber"]) for item in station_items}
    for candidate in candidate_pools:
        if candidate not in shipments_by_pool:
            select_pool(driver, candidate)
            shipments_by_pool[candidate] = read_shipments(driver)
        pool_shipments = shipments_by_pool[candidate]
        matching = [s for s in pool_shipments if _digits(s.order_number) in wanted_orders]
        shipments.extend(matching)
        if pool:
            print(f"[INFO] {len(pool_shipments)} remessa(s) na lista do posto.")
        elif matching:
            print(f"[INFO] Pedido(s) do posto encontrado(s) no Pool '{candidate}'.")
        if not pool and {_digits(s.order_number) for s in shipments} >= wanted_orders:
            break

    items_by_order: Dict[str, List[dict]] = {}
    for item in station_items:
        items_by_order.setdefault(_digits(item["distributorOrderNumber"]), []).append(item)
    results = []
    for order_key, order_items in items_by_order.items():
        same_order = [s for s in shipments if _digits(s.order_number) == order_key]
        rows_by_item = _assign_rows(order_items, same_order)
        results.extend(_check_item(item, rows_by_item[index], log_module) for index, item in enumerate(order_items))
    return [result for result in results if result]


def _assign_rows(order_items: List[dict], same_order: List[Shipment]) -> List[List[Shipment]]:
    """Distribui as linhas da Lista de Remessas de um pedido entre os itens dele: cada
    linha vai para UM item só - o de nome mais específico contido no produto da Vibra.
    Ex.: "GASOLINA C COMUM ADIT PETROBRAS GRID" vai para "Gasolina Comum C Adit Petrobras
    Grid", não para "Gasolina Comum C" (cujas palavras também estão nela). A remessa única
    com nome diferente ("Etanol" x "ETANOL HIDRATADO COMBUSTIVEL") só vale para pedido com
    um item: com mais itens não dá para saber de qual produto ela é."""
    if not order_items[0].get("productName"):
        return [same_order for _ in order_items]  # PEDIDOS_PATH: sem produto, só registra o que a lista mostra
    assigned: List[List[Shipment]] = [[] for _ in order_items]
    for row in same_order:
        row_words = _words(row.product_name)
        candidates = [
            (len(_words(item["productName"])), index)
            for index, item in enumerate(order_items)
            if _words(item["productName"]) <= row_words
        ]
        if candidates:
            best = max(length for length, _ in candidates)
            # Empate = mesmo produto em mais de um item do pedido: a linha vale para todos eles.
            for length, index in candidates:
                if length == best:
                    assigned[index].append(row)
    if len(order_items) == 1 and not assigned[0] and len({_plain(s.product_name) for s in same_order}) == 1:
        item = order_items[0]
        print(
            f"[AVISO] Produto '{item['productName']}' não bate com '{same_order[0].product_name}' - "
            "única remessa do pedido (de um item só), usando ela."
        )
        assigned[0] = list(same_order)
    return assigned


def _check_item(item: dict, rows: List[Shipment], log_module: LogModule) -> Optional[dict]:
    """rows = linhas da Lista de Remessas deste item (_assign_rows): a Vibra divide a
    remessa em linhas (ex.: 10 m³ + 5 m³), então o volume autorizado é a soma.
    Devolve o que reportar."""
    order_number = item["distributorOrderNumber"]
    product_name = item.get("productName")

    label = f"Pedido {item.get('orderNumber') or '-'} | Vibra {order_number} | {product_name or '(sem produto)'}"
    if not rows:
        print(f"[INFO] {label}: fora da Lista de Remessas - ainda não autorizado.")
        log_module.write_comparison(item, None, SITUATION_NOT_AUTHORIZED)
        return None

    volume_liters = round(sum(s.volume_m3 for s in rows) * 1000, 3)
    vibra_item = OrderItem(
        order_number=order_number,
        order_status=LIST_STATUS,
        product_name=rows[0].product_name,
        product_code="",
        base="",
        quantity_liters=volume_liters,
        pending_quantity_liters=volume_liters,
        approved=True,
    )
    if not product_name:
        print(f"[INFO] {label}: {volume_liters:,.0f} L na Lista de Remessas.")
        log_module.write_comparison(item, vibra_item, "AUTORIZADO")
        return None

    # A lista mostra só o saldo ainda não programado: depois de uma viagem cadastrada o
    # volume cai. Item já autorizado não é reduzido por isso.
    authorized_m3 = item.get("authorizedQtyM3")
    if (
        item.get("distributorStatus") == AUTHORIZED_STATUS
        and authorized_m3
        and volume_liters < authorized_m3 * 1000 - QTY_EPSILON_LITERS
    ):
        print(f"[INFO] {label}: {volume_liters:,.0f} L na lista (parte já programada) - mantém {authorized_m3 * 1000:,.0f} L autorizados.")
        log_module.write_comparison(item, vibra_item, SITUATION_KEPT)
        return None

    requested_liters = item["requestedQtyM3"] * 1000
    situation = SITUATION_PARTIAL if volume_liters < requested_liters - QTY_EPSILON_LITERS else SITUATION_TOTAL
    print(f"[OK] {label}: solicitado {requested_liters:,.0f} L | lista {volume_liters:,.0f} L | {situation}")
    log_module.write_comparison(item, vibra_item, situation)
    return {
        "distributorOrderNumber": order_number,
        "productName": product_name,
        "quantityLiters": volume_liters,
        "approved": True,
        "invoiced": False,
    }


def _find_pool(station_item: dict, pools: List[str]) -> Optional[str]:
    """O Pool começa com o CNPJ do posto ("17272550000162 - POSTO ZEPPE ..."): casa por
    ele. Sem CNPJ igual, pelo nome - que não é igual ao do portal ("Rede Zeppe - São
    José" x "POSTO ZEPPE SAO JOSE LTDA (P. SAO JOSE)"): palavras significativas em comum."""
    tax_id = re.sub(r"\D", "", station_item.get("stationTaxId") or "")
    if len(tax_id) == 14:
        for pool in pools:
            if re.sub(r"\D", "", pool.split(" - ", 1)[0]) == tax_id:
                return pool

    best_pool, best_score = None, 0.0
    for name in (station_item.get("stationDistributorName"), station_item.get("stationName")):
        wanted = _significant_words(name or "")
        if not wanted:
            continue
        for pool in pools:
            pool_words = _significant_words(pool.split(" - ", 1)[-1])
            score = len(wanted & pool_words) / len(wanted)
            if score > best_score:
                best_pool, best_score = pool, score
    return best_pool if best_score >= MIN_NAME_SCORE else None


def _plain(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().upper()
    return " ".join(plain.split())


def _words(text: str) -> set:
    return set(re.findall(r"[A-Z0-9]+", _plain(text)))


def _significant_words(text: str) -> set:
    return {word for word in _words(text) if word not in NAME_STOPWORDS and not word.isdigit()}


def _digits(text: str) -> str:
    """Nº do pedido só com dígitos e sem zeros à esquerda ("0265951309" = "265951309")."""
    return re.sub(r"\D", "", text or "").lstrip("0")


def _report_situations(situations: List[dict], config: BotConfig) -> None:
    """Falha aqui não pode derrubar o resultado já coletado e gravado no CSV."""
    print("=" * 55)
    if not situations:
        print("[INFO] Nenhum item a reportar ao Portal Bindi Log.")
        return

    try:
        result = report_item_situations(config.portal_api_url, config.portal_api_token, situations)
        print(f"[OK] {result.get('updated', 0)} item(ns) atualizado(s) no Portal Bindi Log.")
        for entry in result.get("notFound", []):
            print(
                f"[AVISO] {entry.get('distributorOrderNumber')}/{entry.get('productName')}: "
                "não encontrado no Portal Bindi Log."
            )
        for entry in result.get("failed", []):
            order_label = f" (pedido {entry['orderNumber']})" if entry.get("orderNumber") else ""
            print(
                f"[ERRO] {entry.get('distributorOrderNumber')}/{entry.get('productName')}{order_label} "
                f"não foi atualizado no Portal Bindi Log: {entry.get('reason')}"
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[ERRO] Falha ao reportar a situação dos itens ao Portal Bindi Log: {exc}")
