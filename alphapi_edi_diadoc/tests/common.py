# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Общее для тестов модуля: тесты идут и на чистой Odoo 16 Community (нет
плана счетов, валюта компании не рубль, поля КПП нет), и на стенде с копией
рабочей базы (есть поле КПП из сторонней сборки, рублёвая компания, живые
журналы). Здесь — то, что приводит чистую базу к минимальному рабочему виду и
ничего не трогает там, где всё уже есть.
"""

# Поля КПП по порядку предпочтения — то же правило, что у билдера
# (edi.diadoc.builder._edi_requisites). Повторено намеренно: тест проверяет
# метод по независимому правилу, а не по его собственной константе.
KPP_FIELDS = ("iec", "kpp", "x_edi_kpp")


def inn10(base9):
    """ИНН юрлица с верным контрольным разрядом: на базах с проверкой ИНН
    карточку с неверным номером не создать."""
    weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
    check = sum(w * int(d) for w, d in zip(weights, base9)) % 11 % 10
    return base9 + str(check)


# ---------------------------------------------------------------- КПП
def kpp_field_name(record):
    """Имя поля КПП, в которое писать тестовые данные: первое существующее
    у модели записи из iec → kpp → x_edi_kpp."""
    for name in KPP_FIELDS:
        if name in record._fields:
            return name
    raise AssertionError("у модели %s нет ни одного поля КПП" % record._name)


def kpp_vals(env, value):
    """Значения для create/write контрагента: {поле КПП: value}."""
    return {kpp_field_name(env["res.partner"]): value}


def clear_kpp(record):
    """Обнулить КПП у записи (и у партнёра компании) во ВСЕХ полях-кандидатах."""
    records = [record]
    if record._name == "res.company":
        records.append(record.partner_id)
    for rec in records:
        vals = {name: False for name in KPP_FIELDS if name in rec._fields}
        if vals:
            rec.write(vals)


def set_company_kpp(company, value):
    """Записать КПП компании туда, откуда его прочтёт билдер: в первое поле
    самой компании, а если у res.company КПП-полей нет — в поле её партнёра."""
    for name in KPP_FIELDS:
        if name in company._fields:
            company.write({name: value})
            return
    company.partner_id.write({kpp_field_name(company.partner_id): value})


# ---------------------------------------------------------------- валюта
def prepare_rub_company(env):
    """Сделать компанию рублёвой. Возвращает причину пропуска ('' — всё в порядке).

    Компания уже в RUB — ничего не меняем. Не в RUB и проводок нет (чистая
    база) — включаем рубль и переключаем валюту компании (внутри отката теста).
    Не в RUB и проводки есть — это чужая живая база: валюту не трогаем,
    возвращаем причину, тест честно пропускается.
    """
    company = env.company
    rub = env.ref("base.RUB")
    if company.currency_id == rub:
        return ""
    if env["account.move.line"].sudo().search_count(
            [("company_id", "=", company.id)]):
        return "валюта компании не RUB и в базе есть проводки — чужая база"
    if not rub.active:
        rub.sudo().active = True
    company.write({"currency_id": rub.id})
    return ""


# ---------------------------------------------------------------- учёт
def ensure_accounting(env, company=None):
    """Минимальный учёт, чтобы провести счёт клиенту и входящий платёж.

    Для каждого типа счёта (дебиторка, кредиторка, выручка) берётся уже
    существующий счёт компании; создаётся только отсутствующий. Свойства
    «счёт дебиторки/кредиторки» у контрагентов и «счёт дохода» у категорий
    товаров ставятся по умолчанию только если их нет. Есть план счетов —
    ничего не создаётся. Возвращает {"receivable", "payable", "income"}.
    """
    company = company or env.company
    Account = env["account.account"]

    def pick(account_type, code, name, reconcile=False):
        found = Account.search([
            ("company_id", "=", company.id), ("account_type", "=", account_type),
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
    }
    Prop = env["ir.property"].with_company(company)
    defaults = (
        ("property_account_receivable_id", "res.partner", accounts["receivable"]),
        ("property_account_payable_id", "res.partner", accounts["payable"]),
        ("property_account_income_categ_id", "product.category", accounts["income"]),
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
    """Свой свежий журнал: в живых журналах нумерация года израсходована."""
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


# ---------------------------------------------------------------- реквизиты ЭДО
def setup_edo(env, company, kpp="999901001"):
    """Реквизиты ЭДО продавца — только внутри отката теста: ящик, подписант,
    ИНН/КПП (если пусты) и адрес компании (на чистой базе у неё адреса нет, а
    пустой адрес схема ФНС не принимает)."""
    signer = env["res.partner"].create({
        "name": "Иванов Иван Иванович", "function": "Генеральный директор",
    })
    vals = {
        "x_edi_sender_edo_id": "2BM-TEST-0000",
        "x_edi_signer_partner_id": signer.id,
        "x_edi_signer_position": "Генеральный директор",
    }
    if not company.vat:
        vals["vat"] = inn10("999999972")
    company.write(vals)
    # КПП пуст во всех полях-кандидатах — подставляем; есть — не трогаем.
    if not env["edi.diadoc.builder"]._edi_requisites(company)["kpp"]:
        set_company_kpp(company, kpp)
    partner = company.partner_id
    if not (partner.zip or partner.city or partner.street):
        partner.write({
            "zip": "620000", "city": "Екатеринбург", "street": "ул. Тестовая, 1",
            "country_id": env.ref("base.ru").id,
        })
