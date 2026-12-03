# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Общее для тестов модуля: тесты идут и на чистой Odoo 16 Community (нет
плана счетов, у компании не задана страна, журналов нет), и на стенде с копией
рабочей базы (свой план счетов, живые журналы, настроенные свойства). Здесь —
то, что приводит чистую базу к минимальному рабочему виду и ничего не трогает
там, где всё уже есть. Всё созданное живёт внутри отката теста.
"""


# ---------------------------------------------------------------- компания
def ensure_company_country(env, company=None):
    """Страна компании: без неё налог не создать (`account.tax.country_id`
    обязательно и берётся из налоговой страны компании). Задана — не трогаем."""
    company = company or env.company
    if not company.account_fiscal_country_id:
        company.write({"country_id": env.ref("base.ru").id})
    return company.account_fiscal_country_id


# ---------------------------------------------------------------- учёт
def ensure_accounting(env, company=None):
    """Минимальный учёт, чтобы создать черновик счёта поставщика.

    Для каждого типа счёта (кредиторка, расходы) берётся уже существующий счёт
    компании; создаётся только отсутствующий. Свойства «счёт кредиторки» у
    контрагентов и «счёт расходов» у категорий товаров ставятся по умолчанию
    только если их нет: без первого у строки срока оплаты нет счёта учёта, и
    база отвергает счёт поставщика целиком. Есть план счетов — ничего не
    создаётся. Возвращает {"payable", "expense"}.
    """
    company = company or env.company
    Account = env["account.account"]

    def pick(account_types, code, name, reconcile=False):
        found = Account.search([
            ("company_id", "=", company.id),
            ("account_type", "in", account_types),
            ("deprecated", "=", False),
        ], limit=1)
        if found:
            return found
        return Account.create({
            "company_id": company.id, "code": code, "name": name,
            "account_type": account_types[0], "reconcile": reconcile,
        })

    accounts = {
        "payable": pick(("liability_payable",), "ZT2201", "Кредиторка (тест)", True),
        "expense": pick(("expense", "expense_direct_cost"), "ZT5001", "Расходы (тест)"),
    }
    Prop = env["ir.property"].with_company(company)
    defaults = (
        ("property_account_payable_id", "res.partner", accounts["payable"]),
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


# ---------------------------------------------------------------- журналы
def new_journal(env, company, journal_type, name, code_prefix):
    """Свой свежий журнал со свободным кодом (код журнала уникален в компании)."""
    Journal = env["account.journal"]
    codes = ["%s%02d" % (code_prefix, n) for n in range(1, 20)]
    taken = set(Journal.with_context(active_test=False).search([
        ("company_id", "=", company.id), ("code", "in", codes),
    ]).mapped("code"))
    free = [c for c in codes if c not in taken]
    return Journal.create({
        "name": name, "type": journal_type, "code": free[0],
        "company_id": company.id,
    })


def purchase_journal(env, company=None):
    """Журнал закупок компании: существующий, а если его нет (чистая база) —
    свой. Тесты счета не проводят, только создают черновики, поэтому
    израсходованная нумерация живого журнала им не мешает."""
    company = company or env.company
    journal = env["account.journal"].search([
        ("type", "=", "purchase"), ("company_id", "=", company.id),
    ], limit=1)
    return journal or new_journal(env, company, "purchase", "Закупки (тест)", "ZB")


# ---------------------------------------------------------------- налоги
def new_purchase_tax(env, company, name, amount):
    """Свой налог на закупки. Страну компании на чистой базе ставит
    `ensure_company_country` — здесь она вызывается на случай, если тест
    создаёт налог раньше общей подготовки."""
    ensure_company_country(env, company)
    return env["account.tax"].create({
        "name": name, "amount": amount, "amount_type": "percent",
        "type_tax_use": "purchase", "company_id": company.id,
    })
