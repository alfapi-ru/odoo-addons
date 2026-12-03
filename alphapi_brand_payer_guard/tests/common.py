# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License AGPL-3.
"""Общее для тестов модуля: тесты идут и на чистой Odoo 16 Community (нет плана
счетов и журналов, валюта компании любая, демо-данных нет), и на стенде с копией
рабочей базы (свой план счетов, живые журналы с израсходованной нумерацией).
Здесь — то, что приводит чистую базу к минимальному рабочему виду и ничего не
трогает там, где всё уже есть.
"""


def _free_code(model, company, prefix, width):
    """Первый свободный код вида <prefix>01, <prefix>02 … в компании."""
    codes = ["%s%0*d" % (prefix, width, n) for n in range(1, 50)]
    taken = set(model.with_context(active_test=False).search([
        ("company_id", "=", company.id), ("code", "in", codes),
    ]).mapped("code"))
    return [code for code in codes if code not in taken][0]


# ---------------------------------------------------------------- учёт
def ensure_accounting(env, company=None):
    """Минимальный учёт, чтобы создать и провести счёт клиенту и счёт поставщика.

    Для каждого типа счёта (дебиторка, кредиторка, выручка, расходы) берётся уже
    существующий счёт компании; создаётся только отсутствующий. Свойства «счёт
    дебиторки/кредиторки» у контрагентов и «счёт доходов/расходов» у категорий
    товаров ставятся по умолчанию, только если их нет. Есть план счетов — ничего
    не создаётся. Возвращает {"receivable", "payable", "income", "expense"}.

    Вызывать ДО создания собственных тестовых счетов: иначе «уже существующим»
    счётом дебиторки на чистой базе окажется сам тестовый.
    """
    company = company or env.company
    Account = env["account.account"]

    def pick(account_type, code, name, reconcile=False):
        found = Account.search([
            ("company_id", "=", company.id), ("account_type", "=", account_type),
            ("deprecated", "=", False),
        ], limit=1)
        if found:
            return found
        return Account.create({
            "company_id": company.id, "code": code, "name": name,
            "account_type": account_type, "reconcile": reconcile,
        })

    accounts = {
        "receivable": pick("asset_receivable", "ZT1201", "Дебиторка (тест)", True),
        "payable": pick("liability_payable", "ZT2201", "Кредиторка (тест)", True),
        "income": pick("income", "ZT4001", "Выручка (тест)"),
        "expense": pick("expense", "ZT5001", "Расходы (тест)"),
    }
    Prop = env["ir.property"].with_company(company)
    defaults = (
        ("property_account_receivable_id", "res.partner", accounts["receivable"]),
        ("property_account_payable_id", "res.partner", accounts["payable"]),
        ("property_account_income_categ_id", "product.category", accounts["income"]),
        ("property_account_expense_categ_id", "product.category", accounts["expense"]),
    )
    for fname, model, account in defaults:
        if Prop._get(fname, model):
            continue
        Prop.sudo().create({
            "name": fname,
            "company_id": company.id,
            "fields_id": env["ir.model.fields"]._get(model, fname).id,
            "value": "account.account,%d" % account.id,
        })
    return accounts


def new_account(env, company, account_type, name, code_prefix):
    """Свой отдельный счёт расчётов: заведомо не совпадает со счётом по умолчанию,
    код подбирается свободный — в живом плане счетов любой код может быть занят."""
    Account = env["account.account"]
    return Account.create({
        "company_id": company.id,
        "code": _free_code(Account, company, code_prefix, 2),
        "name": name,
        "account_type": account_type,
        "reconcile": True,
    })


# ---------------------------------------------------------------- журналы
def new_journal(env, company, journal_type, name, code_prefix):
    """Свой свежий журнал: на чистой базе журналов нет вовсе, а в живых журналах
    стенда нумерация года израсходована."""
    Journal = env["account.journal"]
    return Journal.create({
        "name": name, "type": journal_type,
        "code": _free_code(Journal, company, code_prefix, 2),
        "company_id": company.id,
    })
