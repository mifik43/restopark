"""Role-aware staff launcher. Navigation is convenience, not authorization."""
from flask import Blueprint, render_template
from staff import current_staff, staff_required, ROLES
bp=Blueprint('workspace',__name__)
MANAGEMENT=('admin','manager')
CASH=(*MANAGEMENT,'cashier')
STOCK=(*MANAGEMENT,'warehouse')
POS=(*CASH,'waiter')
KITCHEN=(*MANAGEMENT,'kitchen')
WAITER=(*MANAGEMENT,'waiter')
# Each destination keeps its own server-side role guard. No user-derived URLs.
SECTIONS=(
    ('Моя работа','Персональные инструменты',(
        ('/personnel','График и табель','Мои смены и фактическое рабочее время',ROLES),
        ('/developer-feedback','Написать разработчику','Сообщить об ошибке или предложить улучшение',ROLES),
    )),
    ('Зал и кухня','Заказы, приготовление и выдача',(
        ('/pos','Залы и счета','План зала, визиты и заказы',POS),
        ('/pos/reservations','Бронирования','Расписание, прибытие гостей и посадка',POS),
        ('/waiter','Экран официанта','Готовые и выданные позиции',WAITER),
        ('/kitchen','Кухня','Цехи, очередь и приготовление',KITCHEN),
        ('/recipes','Технологические карты','Состав и нормы блюд',(*STOCK,'kitchen')),
        ('/kds/settings','Станции и стоп-лист','Настройки рабочих цехов',KITCHEN),
        ('/admin/orders','Журнал заказов','Заказы и учёт расчётов',CASH),
        ('/pos/bill-history','История счетов','Архив посещений и операций',MANAGEMENT),
    )),
    ('Касса и финансы','Расчёты и управленческий анализ',(
        ('/cash','Кассовые смены','Открытие, движения и сверка',CASH),
        ('/payments','Оплаты и возвраты','Внутренний учёт фактических расчётов',CASH),
        ('/admin/sales','Продажи','Дашборд выручки',MANAGEMENT),
        ('/costs','Фактическая себестоимость','Food Cost и стоимость остатков',MANAGEMENT),
        ('/losses','Потери и списания','Недостачи, отмены и выход производства',MANAGEMENT),
    )),
    ('Склад и закупки','Запасы, поставщики и производство',(
        ('/stock','Склад','Остатки и документы',STOCK),
        ('/production','Производство','Полуфабрикаты и фактический выход',STOCK),
        ('/purchases','Закупки','Потребность, заказы и приёмка',STOCK),
        ('/planning','Планирование','Food Cost меню и прогноз закупок',MANAGEMENT),
        ('/suppliers','Поставщики','История цен и предложения',MANAGEMENT),
        ('/supplier-returns','Возвраты поставщикам','Фактические возвраты партий',STOCK),
        ('/supplier-settlements','Взаиморасчёты','Подтверждённые обязательства и оплаты',MANAGEMENT),
    )),
    ('Управление','Каталог, настройки и отчёты',(
        ('/admin','Администрирование','Управление сайтом и меню',('admin',)),
        ('/admin/stats','Статистика игр','Гостевые развлечения',MANAGEMENT),
    )),
)

@bp.get('/workspace')
@staff_required(*ROLES)
def page():
    role=current_staff().role
    groups=[dict(title=title,description=description,links=[dict(href=url,title=name,description=note)
        for url,name,note,roles in links if role in roles]) for title,description,links in SECTIONS]
    return render_template('workspace.html',groups=[group for group in groups if group['links']])

def init_workspace(app):
    app.register_blueprint(bp)
