# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPurchaseMethodGuard(TransactionCase):
    """Гард «Контроль счетов» на карточке услуги.

    Проверяем и то, что гард срабатывает, и то, что он МЯГКИЙ — то есть не
    отнимает у пользователя возможность выбрать «по полученному» осознанно."""

    def test_service_created_with_purchase_control(self):
        """Новая услуга получает «по заказанному», даже если просят обратное."""
        service = self.env["product.template"].create({
            "name": "Тест: услуга по договору",
            "detailed_type": "service",
            "purchase_method": "receive",
        })
        self.assertEqual(service.purchase_method, "purchase")

    def test_goods_keep_receive(self):
        """Складской/расходный товар гард не трогает — для него 'receive' штатен."""
        goods = self.env["product.template"].create({
            "name": "Тест: расходный товар",
            "detailed_type": "consu",
            "purchase_method": "receive",
        })
        self.assertEqual(goods.purchase_method, "receive")

    def test_type_flip_to_service_switches_control(self):
        """Товар перевели в услугу — контроль счетов переставился сам."""
        product = self.env["product.template"].create({
            "name": "Тест: сначала товар",
            "detailed_type": "consu",
            "purchase_method": "receive",
        })
        self.assertEqual(product.purchase_method, "receive")
        product.write({"detailed_type": "service"})
        self.assertEqual(product.purchase_method, "purchase")

    def test_manual_receive_on_saved_service_is_kept(self):
        """Мягкость: осознанный выбор на сохранённой карточке держится."""
        service = self.env["product.template"].create({
            "name": "Тест: услуга с приёмкой по акту",
            "detailed_type": "service",
        })
        self.assertEqual(service.purchase_method, "purchase")
        service.write({"purchase_method": "receive"})
        self.assertEqual(service.purchase_method, "receive")

    def test_copy_of_service_is_clean(self):
        """Дублирование услуги не тащит 'receive' в копию."""
        service = self.env["product.template"].create({
            "name": "Тест: услуга-донор",
            "detailed_type": "service",
        })
        service.write({"purchase_method": "receive"})
        self.assertEqual(service.copy().purchase_method, "purchase")

    def test_fix_helper_is_idempotent(self):
        """Лечилка чинит залипшие карточки и безопасна при повторе."""
        from odoo.addons.alphapi_purchase_account import fix_service_purchase_method

        service = self.env["product.template"].create({
            "name": "Тест: залипшая услуга",
            "detailed_type": "service",
        })
        service.write({"purchase_method": "receive"})

        fix_service_purchase_method(self.env)
        self.assertEqual(service.purchase_method, "purchase")

        fix_service_purchase_method(self.env)
        self.assertEqual(service.purchase_method, "purchase")
