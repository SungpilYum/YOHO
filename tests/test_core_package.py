from PySide6.QtWidgets import QApplication
from yoho.preferences import Preferences
from yoho.dialogs import SettingsDialog
from yoho.app import MainWindow


def test_core_package_disables_only_unavailable_expression_inference(monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr('yoho.expressions.ready',lambda:False)
    prefs=Preferences(expressions=True)
    w=MainWindow(preferences=prefs,workspace_enabled=False)
    assert not w.preferences.expressions
    dialog=SettingsDialog(w.preferences)
    assert not dialog.expressions.isEnabled() and not dialog.expressions.isChecked()
    assert '확장팩' in dialog.expressions.text()
    assert w.table.horizontalHeaderItem(4).text()=='비언어'
    dialog.close();w.close();app.processEvents()
