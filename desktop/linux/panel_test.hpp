// Only compiled into the offscreen fixture driver.
#pragma once

#include <QQuickItem>
#include <QTest>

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
            qWarning() << "Panel test" << page << body << result.toString();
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
    if (page == 0)
        return check(R"JS(
            let runs = win.runs
            if (runs.length < 2) return false
            win.updateRuns(JSON.parse(JSON.stringify(runs)))
            if (win.runs !== runs) return false
            page.events = [{time:1700000000000,worker:1,data:{state:"completed",message:"previous"}}]
            page.selected = runs[1].invocation_id
            if (page.events.length || page.eventsRun !== runs[1].run_id) return false
            win.search = "no matching fixture"
            if (page.eventsRun || page.events.length) return false
            win.search = ""
            page.selected = ""
            page.leader = runs[0].host
            page.status = runs[0].state
            win.runs = [Object.assign({}, runs[0], {host:"Different", state:"running"})]
            let ok = !page.leader && !page.status && page.groups.length === 1
            win.runs = runs
            return ok
        )JS");
    if (page == 4) {
        auto *tray = item("traySwitch");
        auto *spin = item("timeoutSpin");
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
    if (page == 5) {
        // The real preferences reply has arrived. A later catalog reload must
        // still update both controls, without submitting another write.
        auto *tray = item("traySwitch");
        auto *spin = item("timeoutSpin");
        return tray && spin && check(R"JS(
            if (!page.ready || control.value !== 17) return false
            win.cfg = Object.assign({}, win.cfg, {tray:true, timeout_minutes:23})
            return control.value === 23
        )JS", spin) && check("return control.checked && control.enabled && page.ready", tray);
    }
    if (page == 3)
        return check("page.edit('zz-mac'); return page.draft.codex_login && !page.dirty")
            && item("loginWarning");
    if (page != 1 && page != 2)
        return true;

    if (page == 2) {
        auto *step = item("step-0");
        if (!step) {
            qWarning() << "Missing graph step";
            return false;
        }
        auto before = step->position();
        auto start = step->mapToScene({40, 20}).toPoint();
        auto end = start + QPoint(40, 25);
        QTest::mousePress(window, Qt::LeftButton, Qt::NoModifier, start);
        QTest::mouseMove(window, end);
        QTest::mouseRelease(window, Qt::LeftButton, Qt::NoModifier, end);
        if (step->position() == before || !check(R"JS(
            let flow = page.form
            if (page.undo.length !== 1 || flow.pos(0)[0] !== control.x) return false
            page.undoChange()
            if (flow.pos(0)[0] !== control.x || flow.pos(0)[1] !== control.y) return false
            let variant = Object.assign({}, flow.graph, {description:"variant"})
            page.change("variants", [variant])
            let snapshot = JSON.stringify(page.draft)
            flow.keepVariant(variant)
            if (page.draft.variants.length || flow.graph.description !== "variant") return false
            page.undoChange()
            if (JSON.stringify(page.draft) !== snapshot) return false
            page.reset(page.original)
            return true
        )JS", step) || step->position() != before) {
            qWarning() << "Drag or undo failed" << start << before << step->position();
            return false;
        }
        if (!check(R"JS(
            page.key = "renamed"
            page.change("graph", {kind:"multi", nodes:[], workflows:[]})
            return page.form.allowedWorkflows.join(",") === "sibling"
        )JS"))
            return false;
        auto *choice = item("workflow-sibling");
        if (!choice)
            return false;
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
            return true
        )JS"))
            return false;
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
    if (page == 2) {
        if (!type("readPaths", "a, b,") || !type("writePaths", " c ")
            || !check(R"JS(
                let step = page.form.normalizedGraph().nodes[0]
                return step.reads.join("/") === "a/b" && step.writes.join("/") === "c"
            )JS") || !type("stepID", "follow")
            || !check("return !page.validID && !page.form.commitID() && page.form.node.id === 'check'")
            || !type("stepID", "renamed") || !check("return page.validID && !!page.rename"))
            return false;
    }
    // Send while the text editor still owns keyboard focus.
    return check("page.send(false); return page.saving");
}
