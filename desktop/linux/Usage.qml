import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: view
    required property var app
    required property string search
    readonly property var dimensions: ["command","model","integration","workflow","step","participant","lead","provider","funding","workspace"]
    readonly property var titles: [app.t("Commands","Команды"),app.t("Models","Модели"),app.t("Integrations","Интеграции"),
        app.t("Workflows","Сценарии"),app.t("Steps","Шаги"),app.t("Participants","Участники"),app.t("Leads","Ведущие"),
        app.t("Providers","Провайдеры"),app.t("Funding","Источники оплаты"),app.t("Projects","Проекты")]
    property int period: 0
    property int dimension: 0
    property int serial: 0
    property bool loading: false
    property string failure
    property string updated
    property var report: null
    property var expanded: null
    readonly property var total: counters(report?.usage)
    readonly property var rows: {
        const list = report?.breakdown[dimensions[dimension]] || [];
        return list.map(r => Object.assign({counts: counters(r.usage)}, r))
            .sort((a,b) => (b.counts.input ?? b.counts.output ?? -1) - (a.counts.input ?? a.counts.output ?? -1)
                || b.workers - a.workers || a.name.localeCompare(b.name));
    }
    readonly property var filtered: rows.filter(r => name(r).toLowerCase().includes(search))
    function name(row) {
        return row.name ? (dimension === 0 ? "$" : "") + row.name : app.t("Unspecified", "Не указано");
    }
    function number(value, decimals = 0) {
        return value == null ? "—" : value.toLocaleString(Qt.locale(app.ru ? "ru_RU" : "en_US"), "f", decimals);
    }
    function counters(values) {
        const result = {input: null, output: null, extra: []};
        const usage = values || {};
        function add(k, n) {
            if (typeof n !== "number" || !isFinite(n) || n < 0)
                return;
            // Each worker contributes at most one alias per direction. Cache
            // and context readings overlap token counts and stay separate.
            if (["input","input_tokens","prompt_tokens"].includes(k))
                result.input = (result.input || 0) + n;
            else if (["output","output_tokens","completion_tokens"].includes(k))
                result.output = (result.output || 0) + n;
            else
                result.extra.push({key: k, value: n});
        }
        for (const k of Object.keys(usage).sort()) {
            if (k === "cache")
                for (const part of Object.keys(usage.cache || {}))
                    add("cache." + part, usage.cache[part]);
            else
                add(k, usage[k]);
        }
        return result;
    }
    function counterTitle(key) {
        if (["cache.read","cached_input_tokens","cache_read_input_tokens"].includes(key))
            return app.t("Cache reads", "Чтение кэша");
        if (["cache.write","cache_creation_input_tokens"].includes(key))
            return app.t("Cache writes", "Запись в кэш");
        if (key.startsWith("reasoning"))
            return app.t("Reasoning", "Рассуждения");
        if (key.startsWith("total"))
            return app.t("Reported total", "Итого по отчётам");
        if (key === "used")
            return app.t("Context used · sum", "Занято в контексте · сумма");
        if (key === "size")
            return app.t("Context limit · sum", "Лимит контекста · сумма");
        return key;
    }
    function refresh() {
        const args = {action: "analytics", details: true};
        if (period) {
            const now = new Date();
            args.since = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1 - period).getTime();
            args.until = now.getTime() + 1;
        }
        loading = true;
        failure = "";
        app.call("usage-" + (++serial), args);
    }
    onPeriodChanged: {
        report = null;
        expanded = null;
        refresh();
    }
    onDimensionChanged: expanded = null
    onVisibleChanged: {
        if (visible && app.page === 4)
            refresh();
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag !== "usage-" + view.serial)
                return;
            view.loading = false;
            if (message || !view.dimensions.every(k => typeof data?.breakdown?.[k]?.map === "function")
                    || !["runs","workers","observed_workers"].every(k => Number.isInteger(data[k]))) {
                view.report = null;
                view.failure = app.message(message) || app.t("Missing usage breakdown", "Нет детализации расходов");
                return;
            }
            view.report = data;
            view.updated = Qt.formatTime(new Date(), "hh:mm");
        }
    }
    RowLayout {
        x: 18
        height: 60
        width: parent.width - 36
        spacing: 12
        Glass {
            Layout.preferredWidth: 350
            Layout.preferredHeight: 34
            radius: 17
            Row {
                anchors.fill: parent
                anchors.margins: 3
                Repeater {
                    model: [app.t("Today","Сегодня"),app.t("7 days","7 дней"),app.t("30 days","30 дней"),app.t("All time","Всё время")]
                    delegate: AbstractButton {
                        id: segment
                        required property int index
                        required property string modelData
                        readonly property int days: [1,7,30,0][index]
                        width: parent.width / 4
                        height: 28
                        onClicked: view.period = days
                        Accessible.name: modelData
                        Accessible.selected: days === view.period
                        background: Glass {
                            visible: selected || segment.hovered || segment.visualFocus
                            selected: segment.days === view.period
                            edge: segment.visualFocus ? app.accent : app.line
                        }
                        contentItem: Label {
                            text: segment.modelData
                            font.pixelSize: 12
                            font.weight: segment.days === view.period ? Font.DemiBold : Font.Normal
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }
        }
        Item { Layout.fillWidth: true }
        Label {
            color: app.quiet
            font.pixelSize: 12
            text: view.loading ? app.t("Loading…", "Загрузка…") : view.report ? app.t("Updated ", "Обновлено ") + view.updated : ""
        }
        ActionButton {
            iconOnly: true; symbol: "refresh"
            text: app.t("Refresh usage", "Обновить расходы")
            enabled: !view.loading
            onClicked: view.refresh()
        }
    }
    Rectangle { y: 60; width: parent.width; height: 1; color: app.line }
    ColumnLayout {
        visible: !!view.failure || (!!view.report && !view.report.workers)
        anchors.centerIn: parent
        width: parent.width - 80
        spacing: 14
        Glyph {
            Layout.alignment: Qt.AlignHCenter
            symbol: view.failure ? "failed" : "usage"
            tone: app.quiet
            implicitWidth: 44; implicitHeight: 44
        }
        Label {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            font.pixelSize: 18
            font.weight: Font.DemiBold
            text: view.failure ? app.t("Couldn’t load usage","Не удалось загрузить расходы")
                : app.t("No worker calls in this period", "За этот период нет вызовов исполнителей")
        }
        Label {
            visible: !!text
            text: view.failure || (view.report?.truncated ? view.warning : "")
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            color: app.quiet
        }
        ActionButton {
            visible: !!view.failure
            Layout.alignment: Qt.AlignHCenter
            text: app.t("Retry","Повторить")
            onClicked: view.refresh()
        }
    }
    readonly property string warning: app.t("History or group limit reached. Some data is omitted.", "Достигнут лимит истории или групп. Показаны неполные данные.")
    component Extra: GridLayout {
        id: grid
        required property var values
        visible: values.length > 0
        Layout.fillWidth: true
        columns: Math.max(1, Math.floor(width / 232))
        columnSpacing: 18
        Repeater {
            model: grid.values
            delegate: RowLayout {
                required property var modelData
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                Label {
                    readonly property string title: view.counterTitle(modelData.key)
                    text: grid.values.filter(v => view.counterTitle(v.key) === title).length > 1 ? title + " · " + modelData.key : title
                    font.pixelSize: 12
                    color: view.app.quiet
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                }
                Label { text: view.number(modelData.value); font.pixelSize: 12 }
            }
        }
    }
    component Amount: Column {
        required property var value
        required property var total
        required property color ink
        Layout.preferredWidth: 106
        spacing: 5
        Label {
            width: parent.width
            text: view.number(parent.value)
            horizontalAlignment: Text.AlignRight
            font.pixelSize: 14
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 9
        }
        Rectangle {
            width: parent.width
            height: 4
            radius: 2
            color: Qt.alpha(parent.ink, 0.12)
            Rectangle {
                height: 4
                radius: 2
                color: parent.parent.ink
                width: parent.width * Math.min(1, (parent.parent.value || 0) / Math.max(1, parent.parent.total || 0))
            }
        }
    }
    ListView {
        id: table
        visible: !!view.report?.workers
        x: 18; y: 61
        width: parent.width - 36
        height: parent.height - y - 10
        clip: true
        model: view.filtered
        currentIndex: -1
        // The asynchronous response changes the height of the report header.
        onModelChanged: Qt.callLater(() => table.positionViewAtBeginning())
        ScrollBar.vertical: ScrollBar {}
        header: ColumnLayout {
            onHeightChanged: Qt.callLater(() => table.positionViewAtBeginning())
            width: table.width
            spacing: 12
            Item { implicitHeight: 6 }
            RowLayout {
                spacing: 12
                Repeater {
                    model: [app.t("Input tokens","Входящие токены"),app.t("Output tokens","Исходящие токены"),app.t("Estimated API cost","Стоимость API")]
                    delegate: Glass {
                        id: metric
                        required property int index
                        required property string modelData
                        readonly property color ink: [app.teal, app.review, app.quiet][index]
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 88
                        radius: 17
                        tint: Qt.alpha(ink, 0.04)
                        Column {
                            x: 15; width: parent.width - 30
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 10
                            Row {
                                spacing: 6
                                Glyph { symbol: ["input","output","cost"][metric.index]; tone: metric.ink; width: 16; height: 16 }
                                Label { text: metric.modelData; color: app.quiet; font.weight: Font.DemiBold }
                            }
                            Label {
                                width: parent.width
                                font.pixelSize: 24
                                font.weight: Font.DemiBold
                                fontSizeMode: Text.HorizontalFit
                                minimumPixelSize: 14
                                text: metric.index < 2 ? view.number(metric.index === 0 ? view.total.input : view.total.output)
                                    : view.report?.estimated_api_usd == null ? app.t("Unavailable", "Нет данных")
                                    : "$" + view.number(view.report.estimated_api_usd, 6)
                            }
                        }
                    }
                }
            }
            RowLayout {
                Glyph { symbol: "check"; tone: app.quiet; implicitWidth: 15; implicitHeight: 15 }
                Label {
                    text: app.t("Reported usage for ", "Счётчики получены для ") + (view.report?.observed_workers || 0)
                        + app.t(" of ", " из ") + (view.report?.workers || 0) + app.t(" worker calls", " вызовов")
                    font.pixelSize: 12
                    Layout.fillWidth: true
                }
                Label { text: app.t("Runs","Запуски") + " · " + (view.report?.runs || 0); font.pixelSize: 12 }
            }
            Extra { values: view.total.extra }
            Label {
                visible: !!view.report?.partial_workers
                text: app.t("Partial reports","Из них с неполными данными") + " · " + (view.report?.partial_workers || 0)
                color: app.caution
            }
            Label { visible: !!view.report?.truncated; text: view.warning; color: app.caution }
            RowLayout {
                Layout.topMargin: 6
                Label {
                    Layout.fillWidth: true
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    text: app.t("Breakdown", "Детализация")
                }
                Choice {
                    objectName: "usageGroup"
                    model: view.titles
                    selectedIndex: view.dimension
                    onActivated: view.dimension = currentIndex
                    Accessible.name: app.t("Group by","Группировка")
                }
            }
            RowLayout {
                Layout.leftMargin: 32
                Layout.rightMargin: 12
                spacing: 18
                Label { text: view.titles[view.dimension]; Layout.fillWidth: true; color: app.quiet }
                Label { text: app.t("Calls","Вызовы"); Layout.preferredWidth: 60; horizontalAlignment: Text.AlignRight; color: app.quiet }
                Label { text: app.t("Input","Вход"); Layout.preferredWidth: 106; horizontalAlignment: Text.AlignRight; color: app.quiet }
                Label { text: app.t("Output","Выход"); Layout.preferredWidth: 106; horizontalAlignment: Text.AlignRight; color: app.quiet }
            }
            Rectangle { Layout.fillWidth: true; color: app.line; implicitHeight: 1 }
            Label { visible: !table.count; text: app.t("No matching groups", "Нет подходящих групп"); color: app.quiet }
        }
        delegate: AbstractButton {
            id: row
            required property int index
            required property var modelData
            readonly property bool open: view.expanded === modelData.name
            width: table.width
            height: 54 + (open ? detail.implicitHeight + 13 : 0)
            onClicked: {
                view.expanded = open ? null : modelData.name;
                if (open)
                    Qt.callLater(() => table.positionViewAtIndex(row.index, ListView.Contain));
            }
            Accessible.name: view.name(modelData)
            Accessible.expanded: open
            background: Rectangle {
                radius: 13
                color: Qt.alpha(app.ink, row.open || row.hovered ? 0.045 : 0)
                border.color: row.visualFocus ? app.accent : "transparent"
                Rectangle { width: parent.width; y: parent.height - 1; height: 1; color: app.line }
            }
            contentItem: Item {
                RowLayout {
                    x: 12; width: parent.width - 24; height: 54
                    spacing: 18
                    RowLayout {
                        spacing: 8
                        Glyph { symbol: "right"; rotation: row.open ? 90 : 0; implicitWidth: 12; implicitHeight: 12 }
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideMiddle
                            font.pixelSize: 14
                            textFormat: Text.PlainText
                            text: view.name(row.modelData)
                        }
                    }
                    Label { Layout.preferredWidth: 60; horizontalAlignment: Text.AlignRight; text: view.number(row.modelData.workers) }
                    Amount { value: row.modelData.counts.input; total: view.total.input; ink: app.teal }
                    Amount { value: row.modelData.counts.output; total: view.total.output; ink: app.review }
                }
                ColumnLayout {
                    id: detail
                    visible: row.open
                    x: 32; y: 54; width: parent.width - 44
                    spacing: 8
                    Label {
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.family: "monospace"
                        font.pixelSize: 11
                        text: view.name(row.modelData)
                    }
                    Label {
                        color: app.quiet
                        text: app.t("Calls with usage","Вызовы с данными") + " · " + row.modelData.observed_workers + " / " + row.modelData.workers
                    }
                    Row {
                        spacing: 18
                        Repeater {
                            model: ["input", "output"]
                            delegate: Label {
                                required property string modelData
                                visible: view.total[modelData] > 0 && row.modelData.counts[modelData] != null
                                text: (modelData === "input" ? app.t("Share of input","Доля входящих") : app.t("Share of output","Доля исходящих"))
                                    + " · " + view.number(100 * row.modelData.counts[modelData] / (view.total[modelData] || 1), 1) + "%"
                            }
                        }
                    }
                    Extra { values: row.open ? row.modelData.counts.extra : [] }
                }
            }
        }
    }
}
