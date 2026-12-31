// Only compiled into the Qt fixture driver.
#pragma once

#include <algorithm>
#include <QDBusArgument>
#include <QDBusVirtualObject>
#include <QElapsedTimer>
#include <QInputMethodEvent>
#include <QQuickItem>
#include <QSignalSpy>
#include <QTest>

// Use a second connection on the test bus, never the desktop's real name.
class FixturePortal : public QDBusVirtualObject {
    int calls = 0;
  public:
    const QString service = "org.agentroutes.Test.Portal";
    bool start() {
        auto bus = QDBusConnection::connectToBus(QDBusConnection::SessionBus, "folder-test");
        return bus.registerService(service) && bus.registerVirtualObject("/org/freedesktop/portal/desktop", this);
    }
    QString introspect(const QString &) const override { return {}; }
    bool handleMessage(const QDBusMessage &msg, const QDBusConnection &bus) override {
        const auto args = msg.arguments();
        if (msg.member() == "Get" && args.value(1) == "version")
            return bus.send(msg.createReply(QVariant::fromValue(QDBusVariant(4u))));
        if (msg.member() != "OpenFile") return false;
        const auto options = qdbus_cast<QVariantMap>(args.value(2));
        if (!options["directory"].toBool() || options["multiple"].toBool()
            || options["current_folder"].toByteArray() != QFile::encodeName(QDir::homePath() + "/code").append('\0'))
            return false;
        // Cancel the first request. The second uses a different response path.
        const bool cancel = ++calls == 1;
        const auto handle = msg.path() + "/request/" + msg.service().mid(1).replace('.', '_') + "/" +
                            options["handle_token"].toString() + (cancel ? "" : "_other");
        bus.send(msg.createReply(QVariant::fromValue(QDBusObjectPath(handle))));
        QTimer::singleShot(100, this, [handle, bus, cancel] {
            auto answer = QDBusMessage::createSignal(handle, "org.freedesktop.portal.Request", "Response");
            const auto url = QUrl::fromLocalFile(QDir::homePath() + QString::fromUtf8("/code/Проект #1 %20"));
            const QVariantMap data{{"uris", QStringList{url.toString(QUrl::FullyEncoded)}}};
            answer << (cancel ? 1u : 0u) << (cancel ? QVariantMap{} : data);
            bus.send(answer);
        });
        return true;
    }
};

static QQuickItem *visibleItem(QQuickItem *root, const QString &name) {
    if (!root->isVisible())
        return nullptr;
    if (root->objectName() == name)
        return root;
    for (auto *child : root->childItems()) {
        if (auto *match = visibleItem(child, name))
            return match;
    }
    return nullptr;
}

static bool exercisePanel(QQmlApplicationEngine &qml, QQuickWindow *window, int page) {
    auto item = [&](const QString &name) { return visibleItem(window->contentItem(), name); };
    auto check = [&](const QString &body, QQuickItem *control = nullptr) {
        auto script = qml.evaluate("(function(win, page, control) {" + body + "})");
        auto win = qml.newQObject(window);
        auto result = script.call({win, win.property("fixturePage"), qml.newQObject(control)});
        if (result.isError() || !result.toBool()) {
            fprintf(stderr, "Panel test %d: %s (%s)\n", page, qPrintable(body), qPrintable(result.toString()));
            return false;
        }
        return true;
    };
    auto type = [&](const QString &name, const QByteArray &text) {
        auto *field = item(name);
        if (!field) {
            qWarning() << "Missing field" << name;
            return false;
        }
        field->forceActiveFocus();
        QTest::keyClick(window, Qt::Key_A, Qt::ControlModifier);
        for (char key : text)
            QTest::keyClick(window, key);
        if (field->property("text").toString() != QString::fromLatin1(text)) {
            qWarning() << "Unexpected input" << name << field->property("text");
            return false;
        }
        return true;
    };
    auto click = [&](const QString &name) {
        auto *control = item(name);
        if (!control) return false;
        QTest::mouseClick(window, Qt::LeftButton, Qt::NoModifier,
                          control->mapToScene(control->boundingRect().center()).toPoint());
        return true;
    };
    auto replaceText = [&](const QString &name, const QString &value) {
        auto *field = item(name);
        if (!field) return false;
        field->forceActiveFocus();
        QTest::keyClick(window, Qt::Key_A, Qt::ControlModifier);
        // A single replacement, without touching the user's clipboard on Wayland.
        QInputMethodEvent input;
        input.setCommitString(value);
        QCoreApplication::sendEvent(field, &input);
        return field->property("text").toString() == value;
    };
    if (page == 0) {
        const auto initial = qml.newQObject(window).property("runs");
        qml.globalObject().setProperty("fixtureRuns", initial);
        const auto first = "history-" + initial.property(0).property("invocation_id").toString();
        const auto second = "history-" + initial.property(1).property("invocation_id").toString();
        QPointer<QQuickItem> target = item(second);
        if (!target || !click(first)) return false;
        const auto point = target->mapToScene(target->boundingRect().center()).toPoint();
        QTest::mousePress(window, Qt::LeftButton, Qt::NoModifier, point);
        if (!check(R"JS(
            const row = JSON.parse(JSON.stringify(win.runs[0]))
            row.workers[0].progress = {stage:"thinking",at:42}
            const journal = page.journalRequest
            win.updateRuns({order:win.runs.map(r=>r.run_id), updates:[row]})
            return (row.event_cursor == null || page.journalRequest === journal) &&
                win.runs[1] === fixtureRuns[1]
        )JS")) return false;
        QTest::qWait(30);
        QTest::mouseRelease(window, Qt::LeftButton, Qt::NoModifier, point);
        if (!target || target != item(second)
            || !check("return page.run.run_id === fixtureRuns[1].run_id && control.currentIndex === 1",
                      item("activityHistory"))) return false;
        // A newly active job changes the order between mouse-down and mouse-up.
        if (!click(first)) return false;
        QTest::mousePress(window, Qt::LeftButton, Qt::NoModifier, point);
        if (!check(R"JS(
            const ids = fixtureRuns.map(r=>r.run_id)
            win.updateRuns({order:[ids[2],ids[0],ids[1]], updates:[]})
            return true
        )JS")) return false;
        QTest::qWait(45);
        QTest::mouseRelease(window, Qt::LeftButton, Qt::NoModifier, point);
        QTest::qWait(40);
        if (!target || target != item(second)
            || !check("return page.run.run_id === fixtureRuns[1].run_id && control.currentIndex === 2",
                      item("activityHistory"))) return false;
        // A live commit should beat the one-second fallback even when idle.
        auto publish = [&](const QString &state, const QString &expected) {
            QFile signal(QDir::homePath() + "/publish-state");
            if (!signal.open(QIODevice::WriteOnly) || signal.write(state.toUtf8()) < 0)
                return false;
            signal.close();
            QElapsedTimer latency;
            latency.start();
            bool seen = QTest::qWaitFor([&] {
                auto rows = qml.newQObject(window).property("runs");
                return rows.property(0).property("state").toString() == expected
                       && rows.property("length").toInt() == (state == "remove" ? 3 : 200);
            }, 750);
            fprintf(stderr, "Activity %s: %lld ms\n", qPrintable(state), (long long)latency.elapsed());
            return seen;
        };
        auto journalHas = [&](int count) {
            return QTest::qWaitFor([&] {
                return qml.newQObject(window).property("fixturePage").property("eventCount").toInt() == count;
            }, 750);
        };
        if (!publish("queued", "queued")
            || !check(R"JS(
                return page.run.run_id === fixtureRuns[1].run_id && page.live.length === 1 &&
                    control.currentItem.rowKey === page.invocation
            )JS", item("activityHistory"))
            || !click("showLive") || !check("return page.run.state === 'queued'") || !journalHas(1)
            || !publish("running", "running") || !journalHas(2)
            || !check("return page.run.state === 'running'")) return false;
        auto *native = qml.rootContext()->contextProperty("native").value<QObject *>();
        QSignalSpy idle(native, SIGNAL(reply(QString,QVariant,QString)));
        QTest::qWait(1100);
        for (const auto &row : idle) {
            if (row[0].toString() == "activity" || row[0].toString().startsWith("journal-"))
                return false;
        }
        if (!publish("failed", "failed") || !journalHas(3)
            || !check("return page.events.map(e => e.data.state).join() === 'failed,running,queued'")
            || !publish("remove", "completed")
            || !check("page.selected = ''; win.runs = fixtureRuns; return page.live.length === 0")) return false;
        // A newer lead must not displace a selected worker's final state.
        if (!check(R"JS(
            const rows = JSON.parse(JSON.stringify(fixtureRuns))
            for (const row of rows.slice(0, 2)) {
                row.state = row.workers[0].state = "running"
                row.finished = false
                row.invocation_id = rows[0].invocation_id
            }
            rows[0].workers[0].lead = true
            win.runs = rows
            page.selected = rows[2].invocation_id
            return true
        )JS")) return false;
        QTest::qWait(40);
        if (!click(first) || !check(R"JS(
            const worker = JSON.parse(JSON.stringify(win.runs[1]))
            if (page.run.run_id !== worker.run_id) return false
            worker.state = worker.workers[0].state = "failed"
            worker.finished = true
            win.updateRuns({order:win.runs.map(r=>r.run_id), updates:[worker]})
            return page.eventsRun === worker.run_id && page.run.state === "failed"
        )JS")) return false;
        if (!check(R"JS(
            const rows = JSON.parse(JSON.stringify(fixtureRuns))
            rows[0].state = "running"
            rows[0].finished = false
            rows[0].workers[0].state = "running"
            rows[0].workers[0].progress = {stage:"tool",at:1700000000,used:13,size:128,
                steps:[{tool:"edit",state:"in_progress"}]}
            win.runs = rows
            page.selected = rows[1].invocation_id
            return page.live.length === 1 && page.run.state === "completed"
        )JS") || !click("showLive") || !check("return page.run.state === 'running'")) return false;
        if (!check(R"JS(
            return control.text.includes(win.t("Edit", "Изменение файлов")) &&
                control.text.includes("13 / 128")
        )JS", item("agentProgress"))) return false;
        if (!check("win.runs = fixtureRuns; page.selected = ''; return page.live.length === 0")) return false;
        QTest::qWait(40);
        if (!click("agent-1") || !check("return control.text.includes('Verification')", item("agentName")))
            return false;
        if (!check("win.page = 3; return true") || !type("search", "zz-mac")
            || !check("win.page = 0; return true")
            || !check("return control.text.includes('Verification')", item("agentName"))) return false;
        QTest::qWait(240);
        QTest::keyClick(window, Qt::Key_F, Qt::ControlModifier);
        if (!item("search") || !item("search")->hasActiveFocus()) return false;
        // Open the log before the summary has read its second page.
        if (!check("page.selected = win.runs[1].invocation_id; return true") || !click("openLog"))
            return false;
        if (!QTest::qWaitFor([&] {
            return qml.newQObject(window).property("fixturePage").property("eventCount").toInt() == 201;
        }, 1500) || !check(R"JS(
            return page.events.length === 6 && page.events[0].data.message === "Result ready"
                && page.pageStarts.length === 2
        )JS")) return false;
        if (!QTest::qWaitFor([&] { return item("nextLogPage") != nullptr; }, 1500)) return false;
        QTest::qWait(100);
        if (!click("nextLogPage") || !QTest::qWaitFor([&] {
            auto *report = item("reportText");
            return report && report->property("text").toString().contains("Result ready");
        }, 1500)) return false;
        window->grabWindow().save("log.png");
        QTest::keyClick(window, Qt::Key_Escape);
        if (!check("page.selected = ''; return true")) return false;
        if (!check(R"JS(
            let runs = win.runs
            if (runs.length < 2) return false
            page.events = [{time:1700000000000,worker:1,data:{state:"completed",message:"previous"}}]
            page.selected = runs[1].invocation_id
            if (page.events.length || page.eventsRun !== runs[1].run_id) return false
            win.filter = {page:0, text:"no matching fixture"}
            if (page.eventsRun || page.events.length) return false
            win.filter = {page:0, text:""}
            page.selected = ""
            page.leader = runs[0].host
            page.status = runs[0].state
            win.runs = [Object.assign({}, runs[0], {host:"Different", state:"running"})]
            let ok = !page.leader && !page.status && page.groups.length === 1
            win.runs = runs.map((r, i) => Object.assign({}, r, {
                invocation_id: runs[0].invocation_id, invocation_index: 3 - i,
                workflow_call_id: i === 1 ? "other" : "first", workflow: "review", step:"step-" + i,
                workspace: "/tmp/workspace-" + i
            }))
            if (page.groups.length !== 1 || !page.isReturn(2) || page.steps[0].run_id !== runs[2].run_id) return false
            page.selectedRun = runs[1].run_id
            if (page.eventsRun !== runs[1].run_id || page.run.step !== "step-1") return false
            return ok
        )JS")) return false;
        QTest::qWait(35);
        if (!check("return control.activeStep && control.background.selected", item("runStep-1"))
            || !check("return control.text === '/tmp/workspace-1'", item("activityWorkspace"))
            || !click("runStep-0")
            || !check("return page.run.step === 'step-2' && control.text === '/tmp/workspace-2'",
                      item("activityWorkspace"))
            || !check("page.selectedRun = ''; win.runs = fixtureRuns; return true")) return false;
        if (!check(R"JS(
            const nodes = [{id:"scope",requires:[]},{id:"code",requires:["scope"]},
                {id:"tests",requires:["scope"]},{id:"verify",requires:["code","tests"]}]
            const entry = {graph:{nodes:nodes.map(n=>Object.assign(n,{phase:"investigate"}))},layout:{}}
            const rows = JSON.parse(JSON.stringify(fixtureRuns))
            win.runs = rows.slice(0,3).map((r,i)=>Object.assign(r, {
                workflow:"demo",workflow_graph:entry,invocation_id:rows[0].invocation_id,
                invocation_index:3-i,workflow_call_id:i===1?"earlier":"current",
                step:["code","tests","scope"][i],phase:"investigate",state:i===0?"running":"accepted"
            }))
            page.selectedRun = ""
            return page.passSteps.length === 2 && page.run.step === "code"
        )JS")) return false;
        QTest::qWait(50);
        window->grabWindow().save("activity-graph.png");
        if (!check("return control.edges.length === 4", item("activityGraph"))
            || !check("return !control.enabled", item("activityNode-tests"))
            || !click("activityNode-scope")
            || !check(R"JS(
                if (page.run.step !== "scope" || page.eventsRun !== page.run.run_id) return false
                const rows = win.runs.slice()
                const retry = Object.assign({}, rows[0], {run_id:"retry", invocation_index:4, accepted_run:rows[0].run_id})
                const renamed = Object.assign({}, rows[0], {run_id:"new", invocation_index:5, step:"renamed",
                    workflow_graph:{graph:{nodes:[{id:"renamed",phase:"investigate",requires:[]}]}}})
                win.runs = [renamed, retry].concat(rows)
                if (!page.diagram || control.runs.get("code").run_id !== rows[0].run_id) return false
                const skip = Object.assign({}, rows[0], {run_id:"skip", invocation_index:6, step:"tests",
                    state:"skipped", decision:"skipped", skip_reason:"Only prose changed", workers:[]})
                win.runs = [skip].concat(win.runs)
                page.selectedRun = skip.run_id
                return control.runs.get("tests").state === "skipped"
            )JS", item("activityGraph"))
            || !check("return control.visible && control.text.includes('Only prose changed')", item("skipReason"))
            || !check(R"JS(
                page.selectedRun = "new"
                if (control.nodes.length !== 1 || control.nodes[0].id !== "renamed") return false
                page.selectedRun = ""
                page.selected = ""
                win.runs = fixtureRuns
                return true
            )JS", item("activityGraph"))) return false;
        // A live update keeps the chosen worker, but a different run resets it.
        if (!check(R"JS(
            const rows = JSON.parse(JSON.stringify(fixtureRuns))
            rows[0].state = "running"
            rows[0].finished = false
            rows[0].workers[0].state = "running"
            rows[0].workers[1].state = "queued"
            win.runs = rows
            return page.run.state === "running"
        )JS")) return false;
        QTest::qWait(70);
        window->grabWindow().save("running.png");
        auto *stop = item("stopWorker");
        if (!stop) return false;
        auto *bridge = qml.rootContext()->contextProperty("native").value<QObject *>();
        QSignalSpy replies(bridge, SIGNAL(reply(QString,QVariant,QString)));
        auto stopped = [&] {
            return std::count_if(replies.cbegin(), replies.cend(), [](const auto &row) {
                return row[0].toString() == "stop";
            });
        };
        stop->forceActiveFocus();
        QTest::keyPress(window, Qt::Key_Space);
        if (!check(R"JS(
            const rows = JSON.parse(JSON.stringify(win.runs))
            rows[1].state = "running"
            rows[1].finished = false
            rows[1].workers[0].state = "running"
            rows[1].workers[0].lead = true
            win.runs = [rows[1],rows[0]]
            return control.pressed && control.pressedJob !== control.currentJob
                && control.visible && control.text === win.t("Cancel step", "Отменить шаг")
        )JS", stop)) return false;
        QTest::keyRelease(window, Qt::Key_Space);
        // A fresh click must reach the engine, but the stale one must not.
        QTest::keyClick(window, Qt::Key_Space);
        if (!QTest::qWaitFor([&] { return stopped() > 0; }, 1200)) return false;
        QTest::qWait(60);
        if (stopped() != 1) return false;
        return check("win.runs = fixtureRuns; return true");
    }
    if (page == 4) {
        if (!check(R"JS(
            if (!page.report || page.failure || page.report.runs !== 3 ||
                page.total.input !== 18000 || page.total.output !== 1800 ||
                page.report.partial_workers !== 2 || page.report.estimated_api_usd != null ||
                page.total.extra.length !== 2 || page.rows[0].name !== "docs") return false
            page.dimension = 1
            win.filter = {page:4, text:"model 1"}
            let ok = page.filtered.length === 1 && page.filtered[0].counts.input === 6000
            win.filter = {page:4, text:""}
            page.expanded = "Model 1"
            return ok
        )JS")) return false;
        QTest::qWait(60);
        window->grabWindow().save("breakdown.png");
        if (!check("page.period = 7; return page.expanded === null && page.loading")) return false;
        if (!QTest::qWaitFor([&] {
            return !qml.newQObject(window).property("fixturePage").property("loading").toBool();
        }, 1500)) return false;
        return check("return !page.failure && page.report.workers === 0 && !page.rows.length");
    }
    if (page == 5) {
        if (!check("page.section = 'appearance'; return true")) return false;
        auto *tray = item("traySwitch");
        if (!check("page.section = 'commands'; return true")) return false;
        auto *spin = item("timeoutSpin");
        QTest::qWait(40);
        window->grabWindow().save("commands.png");
        if (!check("page.section = 'clients'; return true")) return false;
        QTest::qWait(40);
        window->grabWindow().save("clients.png");
        if (!check("page.section = 'access'; return true")) return false;
        auto *access = item("projectAccess");
        auto settled = [&] {
            return access && QTest::qWaitFor([&] {
                return access->property("pending").toString().isEmpty();
            }, 2000);
        };
        auto press = [&](const QString &name) {
            return check("if (!control.enabled) return false; control.click(); return true", item(name));
        };
        auto *picker = access ? access->findChild<QObject *>("projectFolderPicker") : nullptr;
        const auto typed = QDir::homePath() + "/code";
        const auto selected = typed + QString::fromUtf8("/Проект #1 %20");
        auto pick = [&](const char *action) {
            if (!picker || !press("chooseProjectFolder"))
                return false;
            if (qEnvironmentVariableIsSet("AR_PORTAL_TEST"))
                return QTest::qWaitFor([&] {
                    auto *button = item("chooseProjectFolder");
                    return button && button->isEnabled();
                }, 2000)
                    && !picker->property("visible").toBool();
            if (!QTest::qWaitFor([&] { return picker->property("visible").toBool(); }, 4500))
                return false;
            if (qstrcmp(action, "reject") == 0) {
                QTest::qWait(80);
                bool captured = false;
                for (auto *w : QGuiApplication::topLevelWindows()) {
                    auto *popup = qobject_cast<QQuickWindow *>(w);
                    if (!popup || !popup->isVisible() || popup == window)
                        continue;
                    const QImage shot = popup->grabWindow();
                    shot.save("folder-picker.png");
                    if (shot.isNull())
                        return false;
                    captured = true;
                    // The left margin of both toolbars must follow the panel theme.
                    const bool dark = window->property("dark").toBool();
                    for (int y : {shot.height() / 12, shot.height() * 11 / 12}) {
                        if ((qGray(shot.pixel(shot.width() / 60, y)) < 128) != dark) {
                            qWarning() << "Wrong folder picker toolbar theme";
                            return false;
                        }
                    }
                }
                if (!captured && QGuiApplication::platformName() == "offscreen")
                    return false;
            }
            return picker->setProperty("selectedFolder", QUrl::fromLocalFile(selected))
                && QMetaObject::invokeMethod(picker, action)
                && QTest::qWaitFor([&] { return !picker->property("visible").toBool(); }, 1500);
        };
        if (!settled() || !press("addAccess") || !replaceText("accessPath", typed)
            || !QDir().mkpath(selected) || !pick("reject") || item("accessPath")->property("text") != typed
            || !pick("accept") || item("accessPath")->property("text") != selected
            || !check(R"JS(
                if (control.audience !== "team") return false
                control.chooseIntegration("new-test")
                return !control.team && control.modelOptions.join() === "offline,typed" &&
                    control.audience === "integration" && !control.modelId &&
                    !control.pending && !control.preview && !control.grants.length
            )JS", access)
            || !check("return !control.enabled", item("previewAccess"))
            || !check(R"JS(
                if (!control.textAt(1).includes("$other-team")) return false
                for (let i = 1; i < control.count; ++i)
                    if (/\$(work|personal|sibling)$/.test(control.textAt(i))) return false
                control.activated(1)
                return control.currentIndex === 1
            )JS", item("accessCommand"))
            || !press("previewAccess") || !settled()
            || !check(R"JS(
                const row = control.preview.entries[0]
                return !control.grants.length && !!control.preview.token && control.preview.entries.length === 1
                    && row.team === "other-team" && row.audience === "integration" && row.key === "new-test"
                    && !row.all_projects && !row.full_snapshot && !row.diff && !row.patch
                    && !control.draft.models.length && row.members.length > 0
            )JS", access)
            || !press("editAccess") || !check("return !control.preview && control.editing", access)
            || !press("previewAccess") || !settled() || !press("saveAccess") || !settled()
            || !check("return !control.editing && !control.preview && control.grants.length === 1", access))
            return false;
        QTest::qWait(40);
        window->grabWindow().save("project-access.png");
        if (!press("changeAccess") || item("accessPath")->property("text") != selected
            || !check(R"JS(
                return control.editId === control.grants[0].id && control.team === "other-team" &&
                    control.integration === "new-test" && control.audience === "integration"
            )JS", access)
            || !press("allProjects") || item("accessPath") || item("chooseProjectFolder")
            || !press("previewAccess") || !settled()
            || !check(R"JS(
                return !control.grants[0].all_projects && control.preview.entries[0].all_projects &&
                    control.draft.path === "" && control.draft.edit_id === control.grants[0].id
            )JS", access)
            || !press("saveAccess") || !settled()
            || !check("return control.grants.length === 1 && control.grants[0].all_projects", access)
            || !press("revokeAccess") || !settled() || !check("return control.grants.length === 0", access))
            return false;
        // Back must not silently reselect an excluded provider account.
        if (!press("addAccess") || !replaceText("accessPath", typed)
            || !check("control.team = 'other-team'; control.chooseIntegration('zz-zai'); return true", access)
            || !press("previewAccess") || !settled() || !press("accessAccount0")
            || !press("editAccess") || !press("allProjects") || !press("previewAccess") || !settled()
            || !check("return !control.checked", item("accessAccount0"))
            || !press("accessAccount1") || !check("return !control.enabled", item("saveAccess"))
            || !press("accessAccount1") || !press("saveAccess") || !settled()
            || !check("return control.grants[0].members.length === 1", access)
            || !press("revokeAccess") || !settled())
            return false;
        if (!check("page.section = 'commands'; return true")) return false;
        return tray && spin && check(R"JS(
            control.checked = !win.cfg.tray
            page.finish()
            if (control.checked !== win.cfg.tray) return false
            // Detach the binding again before the successful write below.
            control.checked = win.cfg.tray
            return true
        )JS", tray) && check(R"JS(
            if (!control.enabled || control.value !== 10) return false
            control.value = 17
            control.valueModified()
            return true
        )JS", spin);
    }
    if (page == 6) {
        // The real preferences reply has arrived. A later catalog reload must
        // still update both controls, without submitting another write.
        if (!check("page.section = 'appearance'; return true")) return false;
        auto *tray = item("traySwitch");
        if (!check("page.section = 'commands'; return true")) return false;
        auto *spin = item("timeoutSpin");
        return tray && spin && check(R"JS(
            if (!page.ready || control.value !== 17) return false
            win.cfg = Object.assign({}, win.cfg, {tray:true, timeout_minutes:23})
            return control.value === 23
        )JS", spin) && check("return control.checked && control.enabled && page.ready", tray);
    }
    if (page == 3) {
        auto saved = [&](const QString &key) {
            return QTest::qWaitFor([&] {
                auto editor = qml.newQObject(window).property("fixturePage");
                return !editor.property("saving").toBool() && editor.property("original").toString() == key;
            }, 2000);
        };
        auto restore = [&](const QString &key) {
            if (!click("archive-targets")) return false;
            auto button = "restore-" + key;
            if (!QTest::qWaitFor([&] { return item(button) != nullptr; }, 1500)) return false;
            QTest::qWait(100);
            if (key == "spare") window->grabWindow().save("archive.png");
            return click(button) && saved(key);
        };
        if (!check("win.clearSearch(); page.edit('zz-agy'); return !page.dirty")
            || !QTest::qWaitFor([&] { return item("model-gemini-4-carbon") != nullptr; }, 2000)
            || !check("return control.text === 'gemini-4-neon'", item("connectionModel"))) return false;
        QTest::qWait(100);
        window->grabWindow().save("antigravity.png");
        if (!check("control.click(); return true", item("model-gemini-4-carbon"))
            || !check("return control.text === 'gemini-4-carbon'", item("connectionModel"))
            || !check("control.click(); return !control.enabled", item("refreshModels"))
            || !QTest::qWaitFor([&] { return item("refreshModels")->isEnabled(); }, 3000)
            || !check("return !!control.modelError && control.discovered.models.length === 8",
                      item("integrationEditor"))
            || !check(R"JS(
                control.showModels({available:false, models:[]}, "")
                return !control.discovered.available && control.discovered.models.length === 8
            )JS", item("integrationEditor"))
            || !item("model-gemini-4-carbon")
            || !check("return control.text === 'gemini-4-carbon' && !page.dirty", item("connectionModel")))
            return false;
        if (!check("page.edit('zz-mac'); return page.draft.codex_login && !page.dirty")
            || !item("loginWarning") || !restore("spare")) return false;
        if (!type("search", "spare") || !click("createEntry") || !type("entryID", "lab")
            || !type("entryName", "local lab")) return false;
        auto *kind = item("connectionKind");
        if (!kind) return false;
        kind->forceActiveFocus();
        QTest::keyClick(window, Qt::Key_Down);
        if (!type("connectionProfile", "science") || !check(R"JS(
            return page.draft.kind === "hermes" && page.draft.profile === "science"
        )JS")) return false;
        if (!check(R"JS(
            page.change("proxy", "temporary")
            const serial = control.serial
            control.busy = true
            page.undoChange()
            return !control.busy && control.serial !== serial && page.draft.proxy !== "temporary"
        )JS", item("integrationEditor"))) return false;
        QTest::qWait(40);
        if (!click("saveEntry") || !saved("lab") || !check(R"JS(
            return page.items.some(row => row.key === page.original) && page.draft.name === "local lab"
        )JS")) return false;
        if (!type("entryID", "renamed-lab")) return false;
        QTest::qWait(40);
        if (!click("saveEntry") || !saved("renamed-lab") || !type("entryName", "unsaved")) return false;
        QTest::qWait(40);
        if (!click("library-spare")) return false;
        QTest::qWait(80);
        if (!click("cancelDialog") || !check("return page.draft.name === 'unsaved' && page.dirty")) return false;
        if (!click("deleteEntry")) return false;
        QTest::qWait(80);
        window->grabWindow().save("delete.png");
        if (!click("confirmDialog") || !saved("spare") || !restore("renamed-lab")) return false;
        // Keep drafts in two other tabs, including both undo and redo history.
        // Only the integration ID should follow our own successful rename.
        if (!check(R"JS(
            if (page.dirty || page.draft.profile !== "science" || page.draft.name !== "local lab") return false
            win.page = 1
            const route = win.fixturePage
            route.change("name", "test")
            route.change("name", "undo me")
            route.undoChange()
            win.page = 2
            const workflows = win.fixturePage
            workflows.edit("review")
            workflows.change("name", "test")
            workflows.form.choose(0)
            workflows.form.update("routes", ["team"])
            win.page = 3
            page.edit("test")
            page.changeKey("new-test")
            page.send(false)
            return page.saving
        )JS") || !saved("new-test")) return false;
        if (!check(R"JS(
            win.page = 1
            const route = win.fixturePage
            route.undoChange()
            if (route.dirty || route.draft.participants[0].integration !== "new-test") return false
            route.redoChange()
            route.redoChange()
            if (route.draft.name !== "undo me" || route.draft.participants[0].integration !== "new-test") return false
            route.undoChange()
            if (route.draft.name !== "test" || route.revision !== win.revision) return false
            route.changeKey("other-team")
            route.send(false)
            return route.saving
        )JS") || !saved("other-team")) return false;
        if (!check(R"JS(
            win.page = 2
            const workflows = win.fixturePage
            const step = workflows.form.node
            if (workflows.draft.name !== "test" || workflows.revision !== win.revision ||
                step.participants[0].integration !== "new-test" || step.routes.join() !== "other-team") return false
            workflows.send(false)
            return workflows.saving
        )JS") || !saved("review")) return false;
        return check("win.page = 3; return true");
    }
    if (page != 1 && page != 2)
        return true;

    if (page == 2) {
        if (item("step-0") || !click("editWorkflow")) return false;
        QTest::qWait(100);
        window->grabWindow().save("workflow-editor.png");
        if (!check(R"JS(
            page.form.put("nodes", Array.from({length:40}, (_, i) => ({
                id:"step-" + i, phase:"review", requires: i ? ["step-" + (i - 1)] : []
            })))
            return true
        )JS") || !click("fitWorkflow")) return false;
        QTest::qWait(60);
        auto *canvas = item("graphCanvas");
        auto *first = item("step-0"), *last = item("step-39");
        if (!canvas || !first || !last
            || !canvas->boundingRect().contains(first->mapRectToItem(canvas, first->boundingRect()))
            || !canvas->boundingRect().adjusted(0, 0, 0, -54).contains(last->mapRectToItem(canvas, last->boundingRect())))
            return false;
        window->grabWindow().save("workflow-fit.png");
        if (!click("step-20") || !check("return page.form.current === 20")
            || item("unlink-19-20") || item("unlink-20-21") || !click("step-20")
            || !check("return page.form.current === -1 && page.form.nodes[20].requires[0] === 'step-19'"))
            return false;
        if (!click("step-20") || !click("resetZoom")) return false;
        QTest::qWait(60);
        auto *middle = item("step-20");
        if (!middle || !canvas->boundingRect().adjusted(0, 0, 0, -54)
                .contains(middle->mapRectToItem(canvas, middle->boundingRect()))
            || !item("unlink-19-20") || !item("unlink-20-21")) return false;
        if (!check("page.reset(page.original); control.resetView(0); return true", canvas)) return false;
        if (!check(R"JS(
            const flow = page.form
            flow.put("nodes", [{id:"dupe"}, {id:"dupe"}, {id:"third", phase:"investigate"}])
            flow.choose(2)
            flow.link(1,2)
            return !flow.canLink(1,2) && !flow.canLink(2,1) && !flow.node.requires?.length
        )JS") || !check("return !control.enabled", item("requires-dupe"))) return false;
        if (!check(R"JS(
            const flow = page.form
            flow.put("nodes", [
                {id:"dupe", phase:"investigate"}, {id:"dupe", phase:"investigate"},
                {id:"", phase:"review", requires:["dupe"], reviews:"dupe"}
            ])
            page.change("layout", {dupe:[17,12]})
            flow.choose(1)
            return flow.pos(0).join() !== flow.pos(1).join()
        )JS") || !type("stepID", "second")) return false;
        QTest::keyClick(window, Qt::Key_Return);
        if (!check(R"JS(
            const flow = page.form
            if (flow.nodes.map(n => n.id).join() !== "dupe,second," || control.currentText !== "second"
                || flow.nodes[2].reviews !== "dupe" || flow.nodes[2].requires.join() !== "dupe") return false
            return flow.choose(2)
        )JS", item("stepSelector")) || !type("stepID", "third")) return false;
        QTest::keyClick(window, Qt::Key_Return);
        if (!check(R"JS(
            if (control.currentText !== "third" || page.form.node.id !== "third" || !page.form.canLink(1,2)) return false
            page.undoChange()
            page.form.removeCurrent()
            if (page.form.nodes.length !== 2) return false
            page.reset(page.original)
            return true
        )JS", item("stepSelector"))) return false;
        if (!check(R"JS(
            page.change("layout", {check:[-163,12], follow:[17,-70]})
            const layout = page.submission().layout
            return page.draft.layout.check[0] === -163 && layout.check.join() === "0,82"
                && layout.follow.join() === "180,0" && control.edges[0].horizontal
        )JS", item("graphCanvas"))) return false;
        QTest::qWait(50);
        window->grabWindow().save("workflow-negative.png");
        if (!check(R"JS(
            const flow = page.form
            page.undoChange()
            flow.add()
            flow.link(1,2)
            flow.link(0,2)
            const edge = control.edges.find(e => e.from === 0 && e.to === 2)
            const other = flow.pos(1)
            return edge.lane !== null && (edge.handle[0] > other[0] + 136 || edge.handle[0] < other[0])
        )JS", item("graphCanvas"))) return false;
        QTest::qWait(50);
        window->grabWindow().save("workflow-bypass.png");
        if (!click("unlink-0-2") || !check(R"JS(
            if (page.form.nodes[2].requires.join() !== "follow") return false
            page.reset(page.original)
            return page.form.choose(1)
        )JS")) return false;
        auto *dependency = item("requires-check");
        if (!dependency) return false;
        dependency->forceActiveFocus();
        for (bool included : {false, true}) {
            QTest::keyClick(window, Qt::Key_Space);
            if (item("requires-check") != dependency || !dependency->hasActiveFocus()
                || dependency->property("checked").toBool() != included || !check(R"JS(
                    return page.form.node.requires.includes("check") === control.checked && !page.form.node.reviews
                )JS", dependency)) return false;
        }
        if (!check("page.reset(page.original); return true")) return false;
        QTest::qWait(50);
        auto *step = item("step-0");
        if (!step) {
            qWarning() << "Missing graph step";
            return false;
        }
        if (!click("step-0") || !check("return page.form.current === 0 && page.form.cycles.join() === 'follow'")
            || item("requires-follow") || !item("showCycles")
            || !click("unlink-0-1") || !check(R"JS(
                if (page.form.nodes[1].requires.length || page.form.nodes[1].reviews || page.form.cycles.length) return false
                page.undoChange()
                return page.form.nodes[1].reviews === 'check'
            )JS")) return false;
        auto before = step->position();
        auto start = step->mapToScene({40, 20}).toPoint();
        auto end = start + QPoint(40, 25);
        QTest::mousePress(window, Qt::LeftButton, Qt::NoModifier, start);
        QTest::mouseMove(window, end);
        QTest::mouseRelease(window, Qt::LeftButton, Qt::NoModifier, end);
        if (step->position() == before || !check(R"JS(
            let flow = page.form
            if (flow.canLink(1,0) || flow.canLink(0,1)) return false
            if (page.undo.length !== 1 || flow.pos(0)[0] !== control.x) return false
            page.undoChange()
            return flow.pos(0)[0] === control.x && flow.pos(0)[1] === control.y
        )JS", step) || step->position() != before) {
            qWarning() << "Drag or undo failed" << start << before << step->position();
            return false;
        }
        if (!check(R"JS(
            const flow = page.form
            let variant = Object.assign({}, flow.graph, {description:"variant"})
            page.change("variants", [variant])
            let snapshot = JSON.stringify(page.draft)
            flow.keepVariant(variant)
            if (page.draft.variants.length || flow.graph.description !== "variant") return false
            page.undoChange()
            if (JSON.stringify(page.draft) !== snapshot) return false
            page.reset(page.original)
            flow.add()
            if (flow.current !== 2 || !flow.canLink(1,2)) return false
            flow.link(1,2)
            if (flow.node.requires.join(",") !== "follow" || flow.canLink(2,0)) return false
            page.reset(page.original)
            return true
        )JS")) return false;
        if (!check(R"JS(
            page.key = "renamed"
            page.change("graph", {kind:"multi", nodes:[], workflows:[]})
            return page.form.allowedWorkflows.join(",") === "sibling"
        )JS"))
            return false;
        QTest::qWait(60);
        window->grabWindow().save("workflow-set.png");
        auto *choice = item("workflow-sibling");
        if (!choice)
            return false;
        if (!check(R"JS(
            const alias = page.descriptor("team", {conflict_name:"workflow-team"})
            return alias.subtitle === "$workflow-team · ID team" && control.commandLabel === "$sibling"
        )JS", choice)) return false;
        choice->forceActiveFocus();
        for (bool selected : {true, false}) {
            QTest::keyClick(window, Qt::Key_Space);
            if (item("workflow-sibling") != choice || !choice->hasActiveFocus()
                || choice->property("checked").toBool() != selected || !check(R"JS(
                const flow = page.form
                const ids = flow.workflowChoices
                flow.put("description", "updated")
                return ids === flow.workflowChoices && control.activeFocus
                    && flow.graph.workflows.includes("sibling") === control.checked
            )JS", choice))
                return false;
        }
        if (!check(R"JS(
            page.key = "sibling"
            if (page.form.allowedWorkflows.length !== 0) return false
            page.form.put("workflows", ["sibling","missing"])
            if (page.form.workflowChoices.join(",") !== "sibling,missing") return false
            page.form.put("workflows", [])
            if (page.form.workflowChoices.length) return false
            const saved = page.original
            page.reset("")
            page.revision = "before"
            page.migrationPending = true
            page.refresh()
            if (page.revision !== win.revision || page.migrationPending) return false
            page.reset(saved)
            page.form.current = 0
            return true
        )JS"))
            return false;
    }

    if (page == 2) {
        QTest::qWait(60);
        window->grabWindow().save("workflow-step.png");
        auto *inspector = item("stepInspector");
        auto *outcome = item("stepOutcome");
        if (!inspector || !outcome || !replaceText("stepOutcome", QString("Long outcome\n").repeated(30)))
            return false;
        QTest::keyClick(window, Qt::Key_X);
        QTest::qWait(80);
        auto cursor = outcome->mapRectToItem(inspector, outcome->property("cursorRectangle").toRectF());
        if (cursor.top() < 0 || cursor.bottom() > inspector->height()
            || !check("return page.form.node.outcome.endsWith('x')") || !replaceText("stepOutcome", "Inspect"))
            return false;
    }
    if (page == 1) {
        if (!check(R"JS(
            const original = page.key
            page.change("name", "Temporary")
            page.change("name", page.saved.name)
            if (page.dirty) return false
            page.changeKey("other")
            page.undoChange()
            if (page.key !== original || page.dirty) return false
            page.redoChange()
            if (page.key !== "other" || !page.dirty) return false
            // A preferences reply removes the tray while this draft is hidden.
            win.hide()
            win.trayAvailable = false
            win.quitIfUnreachable()
            return true
        )JS") || !QTest::qWaitFor([&] { return window->isVisible(); }, 1200)) return false;
        if (!check("win.requestQuit(); return page.dirty && page.key === 'other'")) return false;
        QTest::qWait(100);
        window->grabWindow().save("quit.png");
        if (!click("cancelDialog") || !check(R"JS(
            if (!page.dirty || page.key !== "other") return false
            page.undoChange()
            return !page.dirty
        )JS")) return false;
        if (!type("calls-input", "4294967296")) return false;
        if (!check("control.forceActiveFocus(); page.send(false); return !page.saving", item("entryID"))
            || !check("return !control.enabled && page.draft.calls === '4294967296'", item("saveEntry")))
            return false;
        if (!replaceText("calls-input", "4294967295") || !check("return control.enabled", item("saveEntry"))
            || !replaceText("calls-input", "4294967296") || !check("return !control.enabled", item("saveEntry"))
            || !replaceText("calls-input", "1,000") || !check("return !control.enabled", item("saveEntry")))
            return false;
        if (!type("calls-input", "4294967295") || !check(R"JS(
            return control.enabled && page.draft.calls === 4294967295
        )JS", item("saveEntry"))) return false;
        if (!check("page.change('groups', {review:1}); control.click(); return true", item("groupLimits"))
            || !type("limit-review-input", "0") || !check("return !control.enabled", item("saveEntry"))
            || !type("limit-review-input", "2") || !check("return control.enabled", item("saveEntry")))
            return false;
    }
    if (!QTest::qWaitFor([&] { return item("participantModels") != nullptr; }, 1200)) return false;
    if (!check(R"JS(
        const team = control
        if (team.options.models.join() !== "fixture") return false
        team.updateFields({model:"fixture", phase_effort:{review:"xhigh"}})
        if (team.available.join() !== "low,high" || team.unavailablePhases.join() !== "review") return false
        team.updateFields({phases:["implement"], levels:["medium"]})
        if (team.unavailablePhases.join() !== "implement") return false
        page.undoChange()
        page.undoChange()
        return !team.unavailablePhases.length && (win.page === 1 || !page.dirty)
    )JS", item("participants"))) return false;
    if (page == 2) {
        if (!check(R"JS(
            const flow = page.form
            flow.keepVariant(page.draft.variants[1])
            page.undoChange()
            page.redoChange()
            flow.choose(0)
            const graph = page.submission().graph
            const name = graph.nodes[0].participants[0].group
            return name === " review " && graph.groups[name] === 1
        )JS") || !check(R"JS(
            if (!control.enabled || control.checked) return false
            control.click()
            if (!page.submission().graph.nodes[0].project_with_diff) return false
            page.undoChange()
            return !control.checked
        )JS", item("projectWithDiff"))) return false;
    } else {
        if (!check("control.click(); return true", item("participantAdvanced"))
            || !type("participantGroup", " review ")
            || !check("return page.submission().participants[0].group === 'review'")) return false;
    }
    auto *effort = item("effortChoice");
    if (!effort || !check(R"JS(
        const team = control
        const saved = team.person.effort
        team.update("effort", "unsupported")
        return !saved
    )JS", item("participants")) || !check(R"JS(
        return control.currentText === "unsupported" && control.unavailable
    )JS", effort) || !check("control.update('effort',null); return true", item("participants")))
        return false;
    if (!type("modelField", "typed") || !check(R"JS(
        if (!page.dirty || control.person.model !== "typed") return false
        control.selected = control.rows[1].id
        if (control.person.model !== "offline" || control.rows[0].model !== "typed") return false
        if (win.page === 2) {
            let count = page.undo.length
            control.updateFields({phase_effort:{}, effort:"low"})
            if (page.undo.length !== count + 1) return false
            page.undoChange()
        }
        let people = control.rows
        if (people.length !== 100 || new Set(people.map(r => r.id)).size !== 100) return false
        let copy = people.slice()
        copy[50] = Object.assign({}, copy[50], {name:"Changed"})
        control.edited(copy.reverse())
        return true
    )JS", item("participants")))
        return false;
    if (!check("return control.currentIndex === 98", item("participantSelector"))) return false;
    if (page == 2) {
        if (!check("control.click(); return true", item("add-reads")) || !type("reads-0", "src/file,name.swift")
            || !check("control.click(); return true", item("add-reads")) || !type("reads-1", " src/file name.swift ")
            || !check("control.click(); return true", item("add-reads")) || !type("reads-2", " src/a")
            || !check("control.click(); return true", item("add-writes")) || !type("writes-1", " c,d ")
            || !check(R"JS(
                let step = page.form.normalizedGraph().nodes[0]
                return step.reads.join("|") === "src/file,name.swift|src/file name.swift|src/a" && step.writes.join("|") === " src/app |c,d"
            )JS") || !type("stepID", "follow")
            || !check("return !page.validID && !page.form.commitID() && page.form.node.id === 'check'")
            || !type("stepID", "renamed") || !check("return page.validID && !!page.rename"))
            return false;
    }
    // Send while the text editor still owns keyboard focus.
    if (!check("page.send(false); return page.saving")) return false;
    if (page == 1) return true;
    auto savedWorkflow = [&](const QString &key) {
        return QTest::qWaitFor([&] {
            auto editor = qml.newQObject(window).property("fixturePage");
            return !editor.property("saving").toBool() && !editor.property("editingWorkflow").toBool()
                && editor.property("original").toString() == key;
        }, 2000);
    };
    if (!savedWorkflow("review") || !click("createEntry")) return false;
    QTest::qWait(100);
    window->grabWindow().save("workflow-menu.png");
    if (!click("createSet")) return false;
    QTest::qWait(100);
    window->grabWindow().save("workflow-new-set.png");
    if (!check("return page.editingWorkflow && page.form.multi")
        || !type("entryID", "demo") || !type("entryName", "Demo")) return false;
    QTest::qWait(80);
    return click("workflow-review") && check("return page.draft.graph.workflows.join() === 'review'")
        && click("saveEntry") && savedWorkflow("demo");
}
