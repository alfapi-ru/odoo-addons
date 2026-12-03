# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License: LGPL-3
"""Скан QR чека в расход: разбор QR, дубли, кандидаты, права, фото.

Тесты рассчитаны и на чистую базу, и на копию рабочей, поэтому на демо-данные не
опираемся: пользователи, сотрудники и расходы создаются здесь. Даты — 2031 год,
суммы — с копейками, которых в живых расходах нет: иначе в кандидаты попали бы
настоящие черновики автомата разноса (они ищутся по всей базе). Реквизиты чеков
(ФН, ФД, ФП), счёт и штрихкод — синтетические, начинаются с 99999.
"""
from datetime import date, datetime, time, timedelta

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger

REAL_QR = "t=20260314T1021&s=1234.50&fn=9999900701234567&i=12345&fp=9999912345&n=1"
REAL_QR_SECONDS = "t=20260314T102155&s=1234.50&fn=9999900701234567&i=12345&fp=9999912345&n=1"

FN = "9999078900001234"
FP = "9999955555"
PHOTO = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"0" * 64


@tagged("post_install", "-at_install")
class TestReceiptParse(TransactionCase):
    """Разбор строки QR: формат ФНС, пробелы, URL, мусор, чеки не покупки."""

    def _parse(self, qr):
        return self.env["hr.expense"]._alphapi_receipt_parse(qr)

    def test_real_format(self):
        data = self._parse(REAL_QR)
        self.assertEqual(data["dt"], datetime(2026, 3, 14, 10, 21))
        self.assertEqual(data["date"], date(2026, 3, 14))
        self.assertEqual(data["local_dt"], "14.03.2026 10:21")
        self.assertEqual(data["amount"], 1234.5)
        self.assertEqual((data["fn"], data["fd"], data["fp"], data["op"]),
                         ("9999900701234567", "12345", "9999912345", "1"))
        self.assertEqual(data["raw"], REAL_QR)

    def test_real_format_with_seconds(self):
        data = self._parse(REAL_QR_SECONDS)
        self.assertEqual(data["dt"], datetime(2026, 3, 14, 10, 21, 55))
        self.assertEqual(data["date"], date(2026, 3, 14))
        self.assertEqual(data["local_dt"], "14.03.2026 10:21")

    def test_real_receipts_from_production(self):
        # Вид строки — как на чеках с боевой кассы (без секунд, сумма с копейками);
        # сами реквизиты (ФН, ФД, ФП) — синтетические.
        cases = (
            ("t=20260310T1542&s=321.40&fn=9999900900000001&i=40001&fp=9999900002&n=1",
             datetime(2026, 3, 10, 15, 42), 321.40,
             ("9999900900000001", "40001", "9999900002")),
            ("t=20260320T1125&s=654.21&fn=9999900900000002&i=40002&fp=9999900003&n=1",
             datetime(2026, 3, 20, 11, 25), 654.21,
             ("9999900900000002", "40002", "9999900003")),
        )
        for qr, moment, amount, numbers in cases:
            data = self._parse(qr)
            self.assertEqual(data["dt"], moment, qr)
            self.assertEqual(data["date"], moment.date(), qr)
            self.assertEqual(data["amount"], amount, qr)
            self.assertEqual((data["fn"], data["fd"], data["fp"]), numbers, qr)
            self.assertEqual(data["op"], "1", qr)

    def test_spaces_order_and_url(self):
        shuffled = ("  \n fp=9999912345&n=1&i=12345&s=1234.50&t=20260314T1021"
                    "&fn=9999900701234567 \r\n")
        url = "https://ofd.example.com/rec?" + REAL_QR
        for qr in (shuffled, url):
            data = self._parse(qr)
            self.assertEqual(data["fn"], "9999900701234567", qr)
            self.assertEqual(data["fd"], "12345", qr)
            self.assertEqual(data["amount"], 1234.5, qr)
            self.assertEqual(data["raw"], qr.strip(), "храним строку без пробелов по краям")

    def test_leading_zeros_do_not_make_other_receipt(self):
        data = self._parse(REAL_QR.replace("i=12345", "i=0012345").replace(
            "fp=9999912345", "fp=09999912345"))
        self.assertEqual((data["fd"], data["fp"]), ("12345", "9999912345"))

    def test_garbage_rejected(self):
        for qr in (
            "",
            "   ",
            None,
            "https://example.com",
            "ST00012|Name=ООО Ромашка|PersonalAcc=99999810000000000001",
            "9999934567893",
            # нет ФД и ФП
            "t=20260314T1021&s=1234.50&fn=9999900701234567&n=1",
            # дата не в формате ФНС
            "t=2026-03-14&s=1234.50&fn=9999900701234567&i=12345&fp=9999912345&n=1",
            # тринадцатый месяц
            "t=20261314T1021&s=1234.50&fn=9999900701234567&i=12345&fp=9999912345&n=1",
            # сумма не числом и нулевая
            "t=20260314T1021&s=abc&fn=9999900701234567&i=12345&fp=9999912345&n=1",
            "t=20260314T1021&s=0.00&fn=9999900701234567&i=12345&fp=9999912345&n=1",
            # ФН не цифрами
            "t=20260314T1021&s=1234.50&fn=99999007O1234567&i=12345&fp=9999912345&n=1",
            # неизвестный признак расчёта
            "t=20260314T1021&s=1234.50&fn=9999900701234567&i=12345&fp=9999912345&n=7",
        ):
            with self.assertRaises(UserError, msg=repr(qr)) as caught:
                self._parse(qr)
            self.assertIn("не QR-код кассового чека", caught.exception.args[0], repr(qr))

    def test_not_purchase_rejected(self):
        for op in ("2", "4"):
            with self.assertRaises(UserError) as caught:
                self._parse(REAL_QR.replace("n=1", "n=" + op))
            self.assertIn("чек возврата", caught.exception.args[0])
        with self.assertRaises(UserError) as caught:
            self._parse(REAL_QR.replace("n=1", "n=3"))
        self.assertIn("«Расход»", caught.exception.args[0])


@tagged("post_install", "-at_install")
class TestReceiptFlow(TransactionCase):
    """Скан в расход: запись, расхождение, дубль, кандидаты, права, фото, открепление."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.day = date(2031, 3, 14)
        cls.moment = datetime.combine(cls.day, time(10, 21))
        cls.user_a = cls._user("receipt-test-a", "Сотрудник А (тест чека)")
        cls.user_b = cls._user("receipt-test-b", "Сотрудник Б (тест чека)")
        cls.user_lonely = cls._user("receipt-test-c", "Без карточки сотрудника (тест чека)")
        cls.user_portal = new_test_user(
            cls.env, login="receipt-test-portal", name="Портал (тест чека)",
            groups="base.group_portal")
        # Без адреса почты: message_post у такого автора падает, _message_log — нет.
        cls.user_noemail = cls._user("receipt-test-d", "Без почты (тест чека)", email=False)
        Employee = cls.env["hr.employee"]
        cls.employee_a = Employee.create({
            "name": "Сотрудник А (тест чека)",
            "user_id": cls.user_a.id,
            "company_id": cls.company.id,
        })
        cls.employee_b = Employee.create({
            "name": "Сотрудник Б (тест чека)",
            "user_id": cls.user_b.id,
            "company_id": cls.company.id,
        })
        cls.employee_noemail = Employee.create({
            "name": "Сотрудник без почты (тест чека)",
            "user_id": cls.user_noemail.id,
            "company_id": cls.company.id,
        })
        cls.holder = Employee.create({
            "name": "Держатель карты (тест чека)",
            "company_id": cls.company.id,
        })

    @classmethod
    def _user(cls, login, name, **extra):
        return new_test_user(
            cls.env, login=login, name=name, groups="base.group_user",
            company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)], **extra)

    # ------------------------------------------------------------ помощники
    def _qr(self, amount, fd, moment=None, op="1"):
        moment = moment or self.moment
        return "t=%s&s=%.2f&fn=%s&i=%s&fp=%s&n=%s" % (
            moment.strftime("%Y%m%dT%H%M"), amount, FN, fd, FP, op)

    def _expense(self, employee, amount, day=None, **extra):
        vals = {
            "name": "Расход (тест чека)",
            "employee_id": employee.id,
            "date": day or self.day,
            "total_amount": amount,
            "quantity": 1.0,
            "payment_mode": "own_account",
            "company_id": self.company.id,
        }
        vals.update(extra)
        expense = self.env["hr.expense"].create(vals)
        if amount:
            # Как автомат разноса: total_amount досылается записью (обратная запись).
            expense.write({"total_amount": amount})
        return expense

    def _card_draft(self, amount, line_id, day=None, clock="10:21"):
        day = day or self.day
        return self._expense(
            self.holder, amount, day,
            name="Покупка по карте (тест чека)",
            payment_mode="company_account",
            reference="bsl%s" % line_id,
            description="Покупка товара, карта 999999******0000, терминал: TEST SHOP, "
                        "дата операции:%s %s(МСК)" % (day.strftime("%d/%m/%Y"), clock),
        )

    def _find(self, user, qr):
        return self.env["hr.expense"].with_user(user).alphapi_receipt_find(qr)

    # ------------------------------------------------------------ запись чека
    def test_empty_draft_is_filled(self):
        expense = self._expense(self.employee_a, 0.0, self.day - timedelta(days=5))
        result = expense.with_user(self.user_a).alphapi_receipt_apply(self._qr(4321.17, "900001"))
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["filled"])
        self.assertEqual(expense.date, self.day, "дата расхода — дата из чека")
        self.assertAlmostEqual(expense.total_amount_company, 4321.17, places=2)
        self.assertAlmostEqual(expense.alphapi_receipt_amount, 4321.17, places=2)
        self.assertEqual(expense.alphapi_receipt_local_dt, "14.03.2031 10:21")
        self.assertEqual(expense.alphapi_receipt_fd, "900001")
        self.assertTrue(expense.message_ids.filtered(
            lambda message: "900001" in (message.body or "")), "след в ленте расхода")

    def test_mismatch_asks_then_force_keeps_expense(self):
        expense = self._expense(self.employee_a, 1000.0, name="Такси (тест чека)")
        as_a = expense.with_user(self.user_a)
        qr = self._qr(1200.55, "900002")
        result = as_a.alphapi_receipt_apply(qr)
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(len(result["diffs"]), 1, "расходится только сумма")
        self.assertIn("Такси (тест чека)", result["message"])
        self.assertFalse(expense.alphapi_receipt_fn, "без согласия ничего не записано")

        result = as_a.alphapi_receipt_apply(qr, force=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(expense.alphapi_receipt_fd, "900002")
        self.assertAlmostEqual(expense.total_amount_company, 1000.0, places=2,
                               msg="сумму расхода при расхождении не трогаем")

        shifted = self._expense(self.employee_a, 1200.55, self.day - timedelta(days=1))
        result = shifted.with_user(self.user_a).alphapi_receipt_apply(self._qr(1200.55, "900003"))
        self.assertEqual(result["status"], "mismatch", "другая дата — тоже расхождение")

    def test_same_receipt_again_and_other_receipt(self):
        expense = self._expense(self.employee_a, 70.0)
        as_a = expense.with_user(self.user_a)
        qr = self._qr(70.0, "900050")
        self.assertEqual(as_a.alphapi_receipt_apply(qr)["status"], "ok")
        # Тот же чек с секундами и пробелами — это он же.
        again = as_a.alphapi_receipt_apply("  " + qr.replace("T1021", "T102133") + "\n")
        self.assertEqual(again["status"], "ok")
        self.assertTrue(again["already"])
        other = as_a.alphapi_receipt_apply(self._qr(70.0, "900051"))
        self.assertEqual(other["status"], "occupied")
        self.assertEqual(expense.alphapi_receipt_fd, "900050", "прежний чек не затёрт")

    # ------------------------------------------------------------ дубль
    def test_duplicate_between_employees(self):
        mine = self._expense(self.employee_a, 555.55, name="Покупка А (тест чека)")
        qr = self._qr(555.55, "900004")
        self.assertEqual(mine.with_user(self.user_a).alphapi_receipt_apply(qr)["status"], "ok")

        theirs = self._expense(self.employee_b, 555.55, name="Покупка Б (тест чека)")
        result = theirs.with_user(self.user_b).alphapi_receipt_apply(qr)
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["expense_id"], mine.id)
        self.assertIn("Покупка А (тест чека)", result["message"])
        self.assertIn("Сотрудник А (тест чека)", result["message"])
        self.assertFalse(result["can_open"], "чужой расход сотруднику Б не открыть")
        self.assertFalse(theirs.alphapi_receipt_fn)

        found = self._find(self.user_b, qr)
        self.assertEqual(found["status"], "duplicate")
        with self.assertRaises(UserError):
            self.env["hr.expense"].with_user(self.user_b).alphapi_receipt_create(qr, "own_account")
        # Владелец дубль открыть может.
        self.assertTrue(self._find(self.user_a, qr)["can_open"])

    def test_duplicate_sql_guard(self):
        first = self._expense(self.employee_a, 80.0)
        second = self._expense(self.employee_b, 80.0)
        self.assertEqual(first.alphapi_receipt_apply(self._qr(80.0, "900060"))["status"], "ok")
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            second.write({
                "alphapi_receipt_fn": FN,
                "alphapi_receipt_fd": "900060",
                "alphapi_receipt_fp": FP,
            })
            second.flush_recordset()

    # ------------------------------------------------------------ кандидаты
    def test_candidates_amount_window_and_receipt(self):
        amount = 777.77
        exact = self._expense(self.employee_a, amount, self.day + timedelta(days=2),
                              name="Точная сумма (тест чека)")
        company_paid = self._expense(self.employee_a, amount, self.day - timedelta(days=3),
                                     payment_mode="company_account")
        near_kopeck = self._expense(self.employee_a, amount + 0.01)
        far = self._expense(self.employee_a, amount, self.day + timedelta(days=4))
        with_receipt = self._expense(self.employee_a, amount)
        self.assertEqual(with_receipt.with_user(self.user_a).alphapi_receipt_apply(
            self._qr(amount, "900010"))["status"], "ok")
        foreign = self._expense(self.employee_b, amount)
        card = self._card_draft(amount, 999999992)

        found = self._find(self.user_a, self._qr(amount, "900011"))
        self.assertEqual(found["status"], "candidates")
        ids = [candidate["id"] for candidate in found["candidates"]]
        self.assertEqual(ids, [card.id, exact.id, company_paid.id],
                         "ближайшие по времени — первыми; черновик по карте — по дате операции")
        for other in (near_kopeck, far, with_receipt, foreign):
            self.assertNotIn(other.id, ids)
        info = {candidate["id"]: candidate for candidate in found["candidates"]}
        self.assertTrue(info[card.id]["is_card_draft"])
        self.assertFalse(info[card.id]["can_open"], "чужой черновик по карте не открыть")
        self.assertTrue(info[exact.id]["can_open"])

        found_b = self._find(self.user_b, self._qr(amount, "900011"))
        ids_b = [candidate["id"] for candidate in found_b["candidates"]]
        self.assertIn(card.id, ids_b, "черновик по карте из выписки виден всем")
        self.assertIn(foreign.id, ids_b)
        self.assertNotIn(exact.id, ids_b, "обычный расход коллеги не виден")
        self.assertNotIn(company_paid.id, ids_b)

    def test_card_draft_of_colleague_and_foreign_expense(self):
        card = self._card_draft(3210.0, 999999993)
        result = card.with_user(self.user_b).alphapi_receipt_apply(self._qr(3210.0, "900020"))
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["can_open"])
        self.assertEqual(card.alphapi_receipt_fd, "900020")
        self.assertEqual(card.employee_id, self.holder, "расход остаётся на держателе карты")

        foreign = self._expense(self.employee_a, 3210.0, name="Чужой расход (тест чека)")
        with self.assertRaises(UserError) as caught:
            foreign.with_user(self.user_b).alphapi_receipt_apply(self._qr(3210.0, "900021"))
        self.assertNotIsInstance(caught.exception, AccessError)
        self.assertIn("другого сотрудника", caught.exception.args[0])
        # Расход сотруднику Б не виден — отказ не раскрывает ни название, ни владельца.
        self.assertNotIn("Чужой расход (тест чека)", caught.exception.args[0])
        self.assertNotIn("Сотрудник А (тест чека)", caught.exception.args[0])
        self.assertFalse(foreign.alphapi_receipt_fn)

    # ------------------------------------------------------------ граница прав
    def test_portal_user_refused(self):
        expense = self._expense(self.employee_a, 60.0)
        qr = self._qr(60.0, "900070")
        Expense = self.env["hr.expense"].with_user(self.user_portal)
        with self.assertRaises(AccessError) as caught:
            Expense.alphapi_receipt_find(qr)
        self.assertIn("портал", caught.exception.args[0])
        as_portal = expense.with_user(self.user_portal)
        for call in (
            lambda: Expense.alphapi_receipt_create(qr, "own_account"),
            lambda: as_portal.alphapi_receipt_apply(qr),
            lambda: as_portal.alphapi_receipt_link_photo([1]),
            lambda: as_portal.alphapi_receipt_detach(),
        ):
            with self.assertRaises(AccessError):
                call()
        self.assertFalse(expense.alphapi_receipt_fn)

    def test_log_without_sender_email(self):
        """Запись в ленту не требует почты у автора (message_post на стенде падал)."""
        self.assertFalse(self.user_noemail.email)
        expense = self._expense(self.employee_noemail, 0.0)
        as_user = expense.with_user(self.user_noemail)
        self.assertEqual(as_user.alphapi_receipt_apply(self._qr(61.5, "900071"))["status"], "ok")
        photo = self.env["ir.attachment"].with_user(self.user_noemail).create({
            "name": "check.jpg", "raw": PHOTO, "res_model": "hr.expense", "res_id": 0})
        self.assertEqual(as_user.alphapi_receipt_link_photo([photo.id])["status"], "ok")
        as_user.alphapi_receipt_detach()
        logs = expense.message_ids.filtered(lambda message: "900071" in (message.body or ""))
        self.assertGreaterEqual(len(logs), 2, "прикрепление и открепление чека — в ленте")
        self.assertEqual(logs.author_id, self.user_noemail.partner_id)
        self.assertIn(photo, expense.message_ids.attachment_ids, "фото видно в ленте")

    # ------------------------------------------------------------ новый расход
    def test_create_new_expense(self):
        qr = self._qr(2468.02, "900031")
        result = self.env["hr.expense"].with_user(self.user_a).alphapi_receipt_create(
            qr, "company_account")
        self.assertEqual(result["status"], "ok")
        expense = self.env["hr.expense"].browse(result["expense_id"])
        self.assertEqual(expense.employee_id, self.employee_a)
        self.assertEqual(expense.payment_mode, "company_account")
        self.assertEqual(expense.state, "draft")
        self.assertEqual(expense.date, self.day)
        self.assertAlmostEqual(expense.total_amount_company, 2468.02, places=2)
        self.assertEqual(expense.name, "Чек от 14.03.2031 10:21")
        self.assertEqual(expense.alphapi_receipt_fd, "900031")
        self.assertFalse(expense.reference, "ссылку не ставим: автомат считает пустую ручной")
        with self.assertRaises(UserError):
            self.env["hr.expense"].with_user(self.user_a).alphapi_receipt_create(
                qr, "own_account")

    def test_create_without_employee(self):
        with self.assertRaises(UserError) as caught:
            self.env["hr.expense"].with_user(self.user_lonely).alphapi_receipt_create(
                self._qr(111.11, "900032"), "own_account")
        self.assertNotIsInstance(caught.exception, AccessError)
        self.assertIn("Связанный пользователь", caught.exception.args[0])

    def test_create_bad_payment_mode(self):
        with self.assertRaises(UserError):
            self.env["hr.expense"].with_user(self.user_a).alphapi_receipt_create(
                self._qr(111.12, "900033"), "cash")

    # ------------------------------------------------------------ фото
    def test_link_photo_checks(self):
        expense = self._expense(self.employee_a, 99.0)
        Attachment = self.env["ir.attachment"]

        def upload(user, res_id=0, name="check.jpg"):
            # Как /web/binary/upload_attachment с id = 0.
            return Attachment.with_user(user).create({
                "name": name, "raw": PHOTO, "res_model": "hr.expense", "res_id": res_id})

        foreign = upload(self.user_b)
        linked = upload(self.user_a, res_id=expense.id, name="old.jpg")
        mine = upload(self.user_a)
        as_a = expense.with_user(self.user_a)
        for bad in (foreign, linked):
            with self.assertRaises(UserError, msg=bad.name):
                as_a.alphapi_receipt_link_photo([bad.id])
        with self.assertRaises(UserError):
            as_a.alphapi_receipt_link_photo([])
        self.assertFalse(foreign.res_id, "чужое фото осталось ничьим")

        result = as_a.alphapi_receipt_link_photo([mine.id])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(mine.res_id, expense.id)
        self.assertEqual(expense.message_main_attachment_id, mine)

        other = self._expense(self.employee_b, 98.0)
        with self.assertRaises(UserError):
            other.with_user(self.user_a).alphapi_receipt_link_photo([upload(self.user_a).id])

    def test_no_attachment_filter(self):
        with_file = self._expense(self.employee_a, 11.0)
        bare = self._expense(self.employee_a, 12.0)
        self.env["ir.attachment"].create({
            "name": "receipt.pdf", "raw": b"%PDF-1.4 test",
            "res_model": "hr.expense", "res_id": with_file.id})
        Expense = self.env["hr.expense"]
        scope = [("id", "in", (with_file | bare).ids)]
        self.assertEqual(Expense.search(scope + [("alphapi_has_attachment", "=", False)]), bare)
        self.assertEqual(Expense.search(scope + [("alphapi_has_attachment", "=", True)]), with_file)
        self.assertEqual(Expense.search(scope + [("alphapi_has_attachment", "!=", True)]), bare)
        self.assertTrue(with_file.alphapi_has_attachment)
        self.assertFalse(bare.alphapi_has_attachment)

    # ------------------------------------------------------------ открепление
    def test_detach_and_rescan(self):
        expense = self._expense(self.employee_a, 50.0)
        as_a = expense.with_user(self.user_a)
        qr = self._qr(50.0, "900040")
        self.assertEqual(as_a.alphapi_receipt_apply(qr)["status"], "ok")
        self.assertTrue(as_a.alphapi_receipt_can_detach)
        as_a.alphapi_receipt_detach()
        self.assertFalse(expense.alphapi_receipt_fn)
        self.assertFalse(expense.alphapi_receipt_qr)
        self.assertFalse(expense.alphapi_receipt_op)
        self.assertEqual(self._find(self.user_b, qr)["status"], "candidates",
                         "после открепления чек снова свободен")
