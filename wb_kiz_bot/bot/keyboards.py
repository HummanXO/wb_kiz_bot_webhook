from aiogram.types import ReplyKeyboardMarkup, KeyboardButton


def kb_main() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🔁 Рестарт"), KeyboardButton(text="❌ Отмена")],
            [KeyboardButton(text="ℹ️ Помощь")],
        ],
        resize_keyboard=True,
    )


def kb_yes_no() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Печатать"), KeyboardButton(text="❌ Не печатать")],
            [KeyboardButton(text="🔁 Рестарт"), KeyboardButton(text="❌ Отмена")],
        ],
        resize_keyboard=True,
    )


HELP_TEXT = (
    "Как всё работает:\n"
    "1. Сначала кидаешь WB API токен и Excel из личного кабинета (нужны колонки `№ задания` и `Наименование`).\n"
    "2. Я проверяю заказы через /api/v3/orders/status и оставляю только те, что уже в supplierStatus=confirm.\n"
    "3. Для confirm-заказов тяну стикеры /api/v3/orders/stickers — это те самые ярлыки, которые WB просит клеить на коробки.\n"
    "4. По nmId/chrtId дособираю данные карточки: бренд, размер, цвет, артикул и фотку.\n"
"5. Для каждого типа из твоего name2type.csv нужно набрать КИЗы: принимаю текстом (команда `manual`, затем коды построчно) или через .txt/.xlsx с одной колонкой. Формат КИЗ: `01..21..91..` — полный код с криптохвостом без GS. После этого спрашиваю, печатать КИЗ в labels_<type>.pdf или оставить только WB-стикеры.\n"
    "   • ✅ Печатать — в labels_<type>.pdf будет WB-стикер вместе с DataMatrix КИЗ.\n"
    "   • ❌ Не печатать — в labels_<type>.pdf останется чистый WB-стикер, без КИЗ.\n"
    "   В любом случае picking_list_<type>.pdf появляется всегда, а КИЗ попадают в filled.xlsx.\n"
    "6. На выходе получаешь:\n"
    "   • filled.xlsx — исходный Excel с добавленной колонкой «КИЗ»;\n"
    "   • picking_list_<type>.pdf — отдельный лист подбора на каждый тип;\n"
    "   • labels_<type>.pdf — с КИЗ или без, в зависимости от выбранного варианта."
)
