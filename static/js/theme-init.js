(function () {
    "use strict";

    try {
        var theme = window.localStorage.getItem("fj-theme");
        if (theme === "light" || theme === "dark") {
            document.documentElement.setAttribute("data-theme", theme);
        }
    } catch (error) {
        // Le thème suit le système si le stockage est bloqué.
    }
})();
