'use strict';
// Original, family-friendly prompts. No accounts, answers, scores or network requests.
const library = Object.freeze({
  riddles: { title: 'Загадки', cards: [
    ['Я круглая, но не мяч. На мне обед, а сама я не ем. Что я?', 'Тарелка.'],
    ['У меня есть ручка, но я ничего не пишу. Внутри может жить тёплый чай.', 'Кружка.'],
    ['Стоим рядком на столе: одна длиннее, другая мельче. Помогаем есть суп и десерт.', 'Ложки.'],
    ['У него есть зубчики, но оно не кусается: помогает привести волосы в порядок.', 'Расчёска.'],
    ['Когда идёт дождь, раскрываюсь цветком над головой. Кто я?', 'Зонт.'],
    ['Появляется на стене, когда светит лампа. Если лампу выключить, меня не видно.', 'Тень.'],
    ['Иду вверх и вниз, но сам остаюсь неподвижным. По мне шагают.', 'Лестница.'],
    ['Со мной можно путешествовать по городу, не выходя из комнаты. Покажу улицы и парки.', 'Карта города.'],
    ['С каждым днём во мне становится меньше листов, хотя я не дерево. Напоминаю о датах.', 'Отрывной календарь.'],
    ['На столе лежит домик с дверцей. Откроешь его — внутри буквы и истории.', 'Книга (если представить обложку дверцей).'],
    ['Весь день мои стрелки идут по кругу, но никуда не уходят. Что я?', 'Часы со стрелками.'],
    ['Не умею плавать по озеру, зато по бумаге плыву и оставляю цветную дорогу.', 'Карандаш.']
  ]},
  stories: { title: 'Фантазия', cards: [
    ['Представьте кафе на облаке. Что там подают и как гости до него добираются?'],
    ['Придумайте название для маленького робота, который умеет только заботиться о цветах.'],
    ['Если бы у чайника был голос, какую историю он рассказал бы о сегодняшнем утре?'],
    ['У волшебной ложки появилась одна добрая суперсила. Какая?'],
    ['Нарисуйте в воображении остров из фруктов. Что будет его самым высоким холмом?'],
    ['Придумайте меню для смешной лесной столовой, где обедают ёжики и белки.'],
    ['К вам в гости прилетело бумажное облако. Как вы покажете ему город?'],
    ['Продолжите фразу по очереди: «Однажды на нашем столе вырос крошечный лес…»'],
    ['Изобретите новый праздник для всей семьи. Что на нём принято делать?'],
    ['Если бы ваш сегодняшний день был цветом, каким и почему?'],
    ['Придумайте транспорт для путешествия к Луне из обычных предметов.'],
    ['Волшебный почтовый ящик доставляет только добрые пожелания. Какое отправите?']
  ]},
  together: { title: 'Вместе', cards: [
    ['По очереди назовите три вещи, которыми хорош сегодняшний день.'],
    ['Назовите блюда на все буквы слова «суп». Можно придумывать смешные названия.'],
    ['Один человек описывает животное без названия, остальные пытаются угадать.'],
    ['Выберите любую вещь на столе и придумайте ей три необычных применения.'],
    ['Расскажите о любимом времени года, не называя его. Пусть остальные угадают.'],
    ['Посмотрите вокруг и придумайте название для картины, на которой изображён этот зал.'],
    ['Составьте историю из пяти слов. Каждый по очереди добавляет одно предложение.'],
    ['Назовите по одному хорошему качеству каждого участника, если всем это приятно.'],
    ['Покажите руками величину вымышленного фрукта. Остальные придумают ему название.'],
    ['Назовите пять предметов одного цвета. Можно помогать друг другу.'],
    ['Придумайте тихий жест, означающий «спасибо», и покажите его друг другу.'],
    ['Каждый желающий заканчивает фразу: «Больше всего мне сегодня хочется…»']
  ]}
});
const byId = id => document.getElementById(id);
const buttons = [...document.querySelectorAll('[data-topic]')];
const decks = new Map(), positions = new Map();
let topic = 'riddles', revealed = false;
function makeDeck(name) {
  const values = library[name].cards.map((_, i) => i);
  for (let i = values.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i+1));
    [values[i], values[j]] = [values[j], values[i]];
  }
  return values;
}
function resetDeck(name) {
  decks.set(name, makeDeck(name));
  positions.set(name, 0);
}
function display() {
  const data = library[topic], deck = decks.get(topic), position = positions.get(topic);
  const card = data.cards[deck[position]];
  byId('category').textContent = data.title;
  byId('position').textContent = (position+1) + ' / ' + deck.length;
  byId('prompt').textContent = card[0];
  const answer = byId('reveal-text');
  answer.textContent = card[1] || '';
  answer.hidden = !revealed || !card[1];
  const reveal = byId('reveal');
  reveal.hidden = !card[1];
  reveal.setAttribute('aria-expanded', String(Boolean(revealed && card[1])));
  reveal.textContent = revealed ? 'Скрыть ответ' : 'Показать ответ';
  byId('previous').disabled = position === 0;
  byId('next').disabled = position === deck.length-1;
  for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.topic === topic));
}
for (const name of Object.keys(library)) resetDeck(name);
for (const button of buttons) button.addEventListener('click', () => {
  if (!Object.hasOwn(library, button.dataset.topic)) return;
  topic = button.dataset.topic; revealed = false; display();
});
function move(delta) {
  const next = positions.get(topic) + delta;
  if (next < 0 || next >= decks.get(topic).length) return;
  positions.set(topic, next); revealed = false; display();
  // A disabled navigation button is not a useful focus target.
  if (document.activeElement?.disabled) byId('shuffle').focus();
}
byId('previous').addEventListener('click', () => move(-1));
byId('next').addEventListener('click', () => move(1));
byId('reveal').addEventListener('click', () => {revealed = !revealed;display();});
byId('shuffle').addEventListener('click', () => {resetDeck(topic); revealed = false; display();});
display();
