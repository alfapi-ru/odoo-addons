# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Общее для тестов модуля: тесты идут и на чистой Odoo 16 Community (нет
плана счетов и журналов), и на стенде с копией рабочей базы (свой план счетов,
живые журналы, сторонние проверки контрагентов). Здесь — то, что приводит
чистую базу к минимальному рабочему виду и ничего не трогает там, где всё уже
есть.

Тесту строки 8 нужен только журнал продаж: реализация создаётся черновиком и
без строк, а такой документ Odoo 16 создаёт и без плана счетов. Тестам реестра
нужен учёт целиком: проведённый счёт, платёж и свой банковский журнал.
"""


def inn10(base9):
    """ИНН юрлица с верным контрольным разрядом: на базах с проверкой ИНН
    карточку с неверным номером не создать."""
    weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
    check = sum(w * int(d) for w, d in zip(weights, base9)) % 11 % 10
    return base9 + str(check)


def _free_code(model, company, prefix, width):
    """Первый свободный код вида <prefix>01, <prefix>02 … в компании."""
    codes = ["%s%0*d" % (prefix, width, n) for n in range(1, 50)]
    taken = set(model.with_context(active_test=False).search([
        ("company_id", "=", company.id), ("code", "in", codes),
    ]).mapped("code"))
    return [code for code in codes if code not in taken][0]


# ---------------------------------------------------------------- журналы
def new_journal(env, company, journal_type, name, code_prefix, **extra_vals):
    """Свой свежий журнал со свободным кодом."""
    Journal = env["account.journal"]
    vals = {
        "name": name, "type": journal_type,
        "code": _free_code(Journal, company, code_prefix, 2),
        "company_id": company.id,
    }
    vals.update(extra_vals)
    return Journal.create(vals)


def ensure_journal(env, company, journal_type, name, code_prefix):
    """Журнал нужного типа: существующий у компании, а нет ни одного (чистая
    база) — свой свежий. Документы тестов остаются черновиками и нумерацию
    живого журнала не расходуют, поэтому на стенде новый журнал не заводится.
    """
    found = env["account.journal"].search([
        ("company_id", "=", company.id), ("type", "=", journal_type),
    ], limit=1)
    return found or new_journal(env, company, journal_type, name, code_prefix)


# ---------------------------------------------------------------- учёт
def new_account(env, company, account_type, name, code_prefix, reconcile=False):
    """Свой отдельный счёт: код подбирается свободный — в живом плане счетов
    любой код может быть занят."""
    Account = env["account.account"]
    return Account.create({
        "company_id": company.id,
        "code": _free_code(Account, company, code_prefix, 2),
        "name": name,
        "account_type": account_type,
        "reconcile": reconcile,
    })


def ensure_accounting(env, company=None):
    """Минимальный учёт, чтобы создать и провести счёт клиенту.

    Для каждого типа счёта (дебиторка, кредиторка, выручка, расходы) берётся
    уже существующий счёт компании; создаётся только отсутствующий. Свойства
    «счёт дебиторки/кредиторки» у контрагентов и «счёт доходов/расходов» у
    категорий товаров ставятся по умолчанию, только если их нет. Есть план
    счетов — ничего не создаётся. Возвращает
    {"receivable", "payable", "income", "expense"}.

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


def new_bank_journal(env, company, name, code_prefix):
    """Свой банковский журнал, из которого можно провести входящий платёж.

    Счёт журнала и счёт неоплаченных платежей задаются явно: на чистой базе
    без плана счетов Odoo сам их не подберёт, а на стенде свой журнал не
    зависит от настроек живых.
    """
    cash = new_account(env, company, "asset_cash", "Банк (тест реестра)",
                       code_prefix + "1")
    outstanding = new_account(env, company, "asset_current",
                              "Неоплаченные платежи (тест реестра)",
                              code_prefix + "2", reconcile=True)
    journal = new_journal(env, company, "bank", name, code_prefix,
                          default_account_id=cash.id)
    lines = journal.inbound_payment_method_line_ids
    if not lines:
        lines = env["account.payment.method.line"].create({
            "journal_id": journal.id,
            "payment_method_id": env.ref("account.account_payment_method_manual_in").id,
        })
    lines.write({"payment_account_id": outstanding.id})
    return journal
