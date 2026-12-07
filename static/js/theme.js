(function () {
    "use strict";

    var states = ["auto", "light", "dark"];
    var labels = {
        auto: "Automatique",
        light: "Clair",
        dark: "Sombre"
    };
    var root = document.documentElement;

    function readTheme() {
        try {
            var stored = window.localStorage.getItem("fj-theme");
            return states.indexOf(stored) >= 0 ? stored : "auto";
        } catch (error) {
            return "auto";
        }
    }

    function saveTheme(theme) {
        try {
            if (theme === "auto") {
                window.localStorage.removeItem("fj-theme");
            } else {
                window.localStorage.setItem("fj-theme", theme);
            }
        } catch (error) {
            // Le changement reste actif dans cette page.
        }
    }

    function effectiveTheme(theme) {
        if (theme === "light" || theme === "dark") {
            return theme;
        }
        return window.matchMedia &&
            window.matchMedia("(prefers-color-scheme: dark)").matches
            ? "dark"
            : "light";
    }

    function updateTheme(theme) {
        if (theme === "light" || theme === "dark") {
            root.setAttribute("data-theme", theme);
        } else {
            root.removeAttribute("data-theme");
        }

        var effective = effectiveTheme(theme);
        var color = effective === "dark" ? "#0b1220" : "#176391";
        document.querySelectorAll('meta[name="theme-color"]').forEach(function (meta) {
            meta.setAttribute("content", color);
        });

        document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
            var label = "Thème: " + labels[theme];
            button.setAttribute("aria-label", label);
            var use = button.querySelector("use");
            if (use) {
                use.setAttribute(
                    "href",
                    effective === "dark" ? "#fj-icon-sun" : "#fj-icon-moon"
                );
            }
            var labelNode = button.querySelector("[data-theme-label]");
            if (labelNode) {
                labelNode.textContent = labels[theme];
            }
        });

        document.querySelectorAll("[data-theme-status]").forEach(function (status) {
            status.textContent = "Thème " + labels[theme].toLowerCase();
        });
    }

    var theme = readTheme();
    updateTheme(theme);

    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
        button.addEventListener("click", function () {
            var current = readTheme();
            var next = states[(states.indexOf(current) + 1) % states.length];
            saveTheme(next);
            theme = next;
            updateTheme(theme);
        });
    });

    if (window.matchMedia) {
        var media = window.matchMedia("(prefers-color-scheme: dark)");
        var handleSystemTheme = function () {
            if (readTheme() === "auto") {
                updateTheme("auto");
            }
        };
        if (media.addEventListener) {
            media.addEventListener("change", handleSystemTheme);
        } else if (media.addListener) {
            media.addListener(handleSystemTheme);
        }
    }
})();
