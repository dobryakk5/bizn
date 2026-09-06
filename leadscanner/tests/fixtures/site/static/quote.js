// Форма "Получить КП" отправляется без вызова reachGoal —
// конверсия клиентски не фиксируется (ТЗ §23).
document.addEventListener('DOMContentLoaded', function () {
  var form = document.getElementById('quote-form');
  if (!form) return;
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    fetch('/ajax/order.php', {method: 'POST', body: new FormData(form)});
  });
});

// Живой AJAX-запрос, который отдаёт 500 — то, что сканер обязан найти (ТЗ §17).
fetch('/api/prices').catch(function () {});
// Шум, который сканер обязан проигнорировать (ТЗ §56).
fetch('https://ads.example.invalid/pixel.gif').catch(function () {});
