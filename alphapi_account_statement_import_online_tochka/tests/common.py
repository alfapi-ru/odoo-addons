# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License AGPL-3.
"""Общее для тестов модуля.

Тесты идут в двух окружениях: на чистой Odoo 16 Community с модулями OCA (плана
счетов нет, валюта компании не рубль) и на стенде с копией рабочей базы (рублёвая
компания со своим планом счетов, живые журналы и банковские счета). Здесь — то,
что доводит чистую базу до минимального рабочего вида и ничего не трогает там,
где всё уже есть. Всё созданное живёт внутри отката теста.
"""

# Вымышленные наборы: номер счёта и код журнала берутся первыми свободными, чтобы
# не столкнуться с тем, что уже заведено в базе. Номера счетов начинаются на 99999:
# настоящих расчётных счетов с таким началом не бывает.
ACC_NUMBER_CANDIDATES = ["9999981000000000000%d" % tail for tail in range(1, 10)]
JOURNAL_CODE_CANDIDATES = ["ZTK%02d" % number for number in range(1, 10)]
SUSPENSE_CODE_CANDIDATES = ["ZT57%02d" % number for number in range(1, 10)]


def free_acc_number(env, partner):
    """Вымышленный номер счёта, которого нет у партнёра.

    Уникальность в базе — по паре (номер, партнёр): повторное создание падает на
    ограничении res_partner_bank_unique_number.
    """
    PartnerBank = env["res.partner.bank"].with_context(active_test=False)
    for number in ACC_NUMBER_CANDIDATES:
        taken = PartnerBank.search_count(
            [
                ("sanitized_acc_number", "=", number),
                ("partner_id", "=", partner.id),
            ]
        )
        if not taken:
            return number
    raise AssertionError(
        "все вымышленные номера счетов заняты — расширьте ACC_NUMBER_CANDIDATES"
    )


def free_journal_code(env, company):
    """Код журнала, свободный в этой компании (в том числе среди архивных)."""
    Journal = env["account.journal"].with_context(active_test=False)
    for code in JOURNAL_CODE_CANDIDATES:
        if not Journal.search_count(
            [("code", "=", code), ("company_id", "=", company.id)]
        ):
            return code
    raise AssertionError(
        "все вымышленные коды журналов заняты — расширьте JOURNAL_CODE_CANDIDATES"
    )


def ensure_suspense_account(env, company):
    """Транзитный счёт компании: без него Odoo не создаёт строку выписки.

    На базе с планом счетов он уже задан — возвращаем его и ничего не меняем. На
    чистой базе плана счетов нет: заводим один счёт и записываем его в настройку
    компании. Делать это нужно ДО создания журнала банка: журнал запоминает
    транзитный счёт компании в момент создания.
    """
    suspense = company.account_journal_suspense_account_id
    if suspense:
        return suspense
    Account = env["account.account"].with_context(active_test=False)
    taken = set(
        Account.search(
            [
                ("company_id", "=", company.id),
                ("code", "in", SUSPENSE_CODE_CANDIDATES),
            ]
        ).mapped("code")
    )
    free = [code for code in SUSPENSE_CODE_CANDIDATES if code not in taken]
    if not free:
        raise AssertionError(
            "все вымышленные коды счетов заняты — расширьте SUSPENSE_CODE_CANDIDATES"
        )
    suspense = env["account.account"].create(
        {
            "company_id": company.id,
            "code": free[0],
            "name": "Транзитный счёт банка (тест)",
            "account_type": "asset_current",
        }
    )
    company.account_journal_suspense_account_id = suspense
    return suspense


def rub_journal_vals(env, company):
    """Значения журнала, при которых он ведётся в рублях.

    Счёт в Точке рублёвый, и операции в подменённых ответах банка — в RUB. Компания
    уже рублёвая — добавлять нечего. Иначе (чистая база) рубль включается и
    ставится валютой самого журнала: валюту компании не трогаем.
    """
    rub = env.ref("base.RUB")
    if company.currency_id == rub:
        return {}
    if not rub.active:
        rub.sudo().active = True
    return {"currency_id": rub.id}


def new_tochka_journal(env, company, bank_account):
    """Свежий журнал банка с провайдером Точки поверх минимального учёта."""
    ensure_suspense_account(env, company)
    code = free_journal_code(env, company)
    vals = {
        "name": "Точка (тест %s)" % code,
        "type": "bank",
        "code": code,
        "company_id": company.id,
        "bank_statements_source": "online",
        "online_bank_statement_provider": "tochka",
        "bank_account_id": bank_account.id,
    }
    vals.update(rub_journal_vals(env, company))
    return env["account.journal"].create(vals)
