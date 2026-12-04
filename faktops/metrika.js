(() => {
    const counterId = __COUNTER_ID__;
    window.ym = window.ym || function () {
        (window.ym.a = window.ym.a || []).push(arguments);
    };
    window.ym.l = Date.now();

    const tag = document.createElement('script');
    tag.async = true;
    tag.src = 'https://mc.yandex.ru/metrika/tag.js?id=' + counterId;
    document.head.append(tag);

    window.ym(counterId, 'init', {webvisor: true, accurateTrackBounce: true, disableYtm: true});
    window.addEventListener('faktops-lead-accepted', () => {
        window.ym(counterId, 'reachGoal', 'lead_accepted');
    });
})();
