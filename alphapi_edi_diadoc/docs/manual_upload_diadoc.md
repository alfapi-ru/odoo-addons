# Uploading a UPD to Kontur.Diadoc by hand

The module builds and validates the XML. Sending and signing are done by hand in
the Diadoc web interface.

## Steps

1. **Build the XML in Odoo**
   - Open a posted customer invoice.
   - Run **Action (⚙) → «Сформировать УПД 5.03 (Диадок)»**.
   - In the wizard, check the signer (change it if needed) and press
     **«Сформировать и проверить»**.
   - If the XSD check passes, download the file `ON_NSCHFDOPPR_….xml`.
   - If an error is shown, fix the data in the invoice or in the settings and repeat.

2. **Upload to Diadoc**
   - Sign in to Kontur.Diadoc with your organisation's account.
   - **«Создать» → «Загрузить готовый документ»** (or «Загрузить из файла»).
   - Choose the downloaded `.xml`. Diadoc checks the file against its own schema.
   - Choose the **recipient**: the file does not carry a real recipient box unless
     you entered one in the wizard.

3. **Sign and send**
   - Sign the document with your qualified electronic signature in Diadoc.
   - Send it to the counterparty.
   - The further status (signed or rejected by the recipient) is tracked in Diadoc.

## Common errors

| Message | Cause and fix |
|---|---|
| The Diadoc box identifier is not set | Fill it in Settings → Accounting → «ЭДО Контур.Диадок» |
| The signer is not set | Fill «Подписант ЭДО» on the company, or set up authorised persons if your database has them |
| The signer's name must contain surname and first name | Name the signer contact as «Фамилия Имя [Отчество]» |
| The KPP of a legal entity is empty | Fill the KPP on the partner or company card |
| Only RUB is supported | A limit of the current version |
| The entrepreneur's name could not be parsed | Name the partner card «ИП Фамилия Имя Отчество» |
| XSD: a required attribute is missing | Check that the invoice and partner details are filled in |
| Diadoc: the file name does not match `ИдФайл` | Do not rename the downloaded file |

## Notes

- The file is encoded in `windows-1251`, as FNS and Diadoc require. Do not re-save
  it in UTF-8.
- For **goods**, set the OKEI code on the unit of measure; **services** do not need it.
