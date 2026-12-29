"""Per-user layouts and profiles, independent of the active PDF and review session.

A profile is a layout (toolbars and panels) with the settings of new markups, the changed shortcuts and the Tool
Chest sets that are hidden. Layouts saved before there were profiles hold only the first and still load."""
import base64
import json

from PyQt5 import QtCore, QtWidgets as W

from . import arrangement, shortcuts
from .page_tools_ui import save_name

MAX_BYTES = 512_000
MAX_STATE = 65_536
MAX_PROFILES = 100
_FILTER = "OpenRevu profile (*.orprofile)"


LAYOUTS = {'Reading': (), 'Review': ('Thumbnails', 'Properties', 'Markups List'),
           'Estimating': ('Sheets', 'Measurements', 'Markups List')}


def apply(window, name):
    if name in LAYOUTS:
        for dock in (window.left_dock, window.right_dock, window.d_markups):
            dock.hide()
        for panel in LAYOUTS[name]:
            window.show_panel(panel)
    else:
        profile = window.prefs.get('workspaces', {}).get(name)
        if not profile or not window.restoreState(profile['state']):
            window.statusBar().showMessage('Could not restore workspace', 5000)
            return
        for tabs, key in ((window.left_tabs, 'left'), (window.right_tabs, 'right')):
            tabs.setCurrentIndex(profile[key])
    window.prefs.set('profile', name)
    problem = None if name in LAYOUTS else _use(window, profile)
    window.statusBar().showMessage(f'Workspace: {name}. {problem}' if problem else f'Workspace: {name}',
                                   8000 if problem else 3000)


def _use(window, profile):
    """Put the profile's settings in force; what could not be done, as a sentence."""
    problems = []
    if 'props' in profile:
        props = profile['props']
        cv = window.cv
        if cv:
            cv.scene().clearSelection()                 # or the new settings would go onto the selected markup
        window.color = tuple(props['color'])
        window.fill_color = tuple(props['fill']) if props['fill'] else None
        window._each_canvas('color', window.color)
        window._each_canvas('fill', window.fill_color)
        window._busy, busy = True, window._busy
        try:
            window.w_width.setValue(props['width'])
            window.w_opacity.setValue(props['opacity'])
        finally:
            window._busy = busy
        window._each_canvas('width', window.w_width.value())
        window._each_canvas('opacity', window.w_opacity.value())
        window._paint_swatch(window.btn_stroke, window.color)
        window._paint_swatch(window.btn_fill, window.fill_color)
        window.act_keep.setChecked(props['keep'])
    if 'shortcuts' in profile:
        keys = window.shortcuts.merged(profile['shortcuts'])
        if window.shortcuts.conflicts(keys):
            problems.append('The shortcuts of this profile clash, so they were not used.')
        else:
            window.shortcuts.store(keys)
    if 'hidden_sets' in profile:
        chest = window.chest
        try:
            for sid in chest.order:
                hidden = True if chest.set_name(sid) in profile['hidden_sets'] else None
                if bool(chest.get(sid, 'hidden', False)) != bool(hidden):
                    chest.set(sid, 'hidden', hidden)
        except (OSError, ValueError) as e:
            problems.append(f'The Tool Chest sets could not be changed: {e}.')
        window._refresh_chest()
    if 'panes' in profile:
        try:
            arrangement.apply_layout(window, arrangement.check(json.loads(profile['panes'])))
        except (ValueError, TypeError, RecursionError):
            problems.append('The panes of this profile could not be read.')
    return ' '.join(problems)


def capture(window):
    """The profile as the window is now."""
    cv, chest = window.cv, window.chest
    return dict(
        state=window.saveState(), left=window.left_tabs.currentIndex(), right=window.right_tabs.currentIndex(),
        props=dict(color=list(window.color), fill=list(window.fill_color) if window.fill_color else None,
                   width=cv.width if cv else window.w_width.value(),
                   opacity=cv.opacity if cv else window.w_opacity.value(), keep=window.act_keep.isChecked()),
        shortcuts=window.shortcuts.changes(window.shortcuts.current()),
        hidden_sets=[chest.set_name(s) for s in chest.order if chest.get(s, 'hidden', False)],
        panes=json.dumps(arrangement.describe(window, files=False)))


def _name(text):
    name = str(text).strip()
    if not name or len(name) > 60 or not name.isprintable():
        raise ValueError('a profile needs a name of up to 60 characters')
    if name in LAYOUTS:
        raise ValueError('choose a different name from the built-in layouts')
    return name


def export(window, name, path):
    profile = dict(window.prefs.get('workspaces', {})[name])
    profile['state'] = base64.b64encode(bytes(profile['state'])).decode('ascii')
    if 'panes' in profile:
        profile['panes'] = json.loads(profile['panes'])
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'openrevu_profile': 1, 'name': name, **profile}, f, indent=1, ensure_ascii=False)


def _without_files(shape):
    """A profile arranges what is open: it never opens a file, whatever one from elsewhere names."""
    nodes = [shape['panes'], *(w['panes'] for w in shape['windows'])]
    while nodes:
        node = nodes.pop()
        node.pop('tabs', None)
        nodes += node.get('panes', [])


def read(window, path):
    """(name, profile) from a file of someone else's, every value checked."""
    with open(path, 'rb') as f:
        data = f.read(MAX_BYTES + 1)
    bad = ValueError('that is not an OpenRevu profile file')
    if len(data) > MAX_BYTES:
        raise bad

    def number(value, low, high):
        if type(value) not in (int, float) or not low <= value <= high:
            raise bad
        return float(value)

    def colour(value):
        if not isinstance(value, list) or len(value) != 3:
            raise bad
        return [number(v, 0, 1) for v in value]

    try:
        raw = json.loads(data.decode('utf-8'))
        if raw['openrevu_profile'] != 1 or not isinstance(raw['state'], str):
            raise bad
        state = base64.b64decode(raw['state'], validate=True)
        if len(state) > MAX_STATE:
            raise bad
        profile = dict(state=QtCore.QByteArray(state))
        for key, tabs in (('left', window.left_tabs), ('right', window.right_tabs)):
            if type(raw[key]) is not int or not 0 <= raw[key] < tabs.count():
                raise bad
            profile[key] = raw[key]
        if 'props' in raw:
            props = raw['props']
            profile['props'] = dict(
                color=colour(props['color']), fill=None if props['fill'] is None else colour(props['fill']),
                width=number(props['width'], .25, 40), opacity=number(props['opacity'], .05, 1),
                keep=props['keep'] is True)
        if 'shortcuts' in raw:
            profile['shortcuts'] = shortcuts.checked(dict(raw['shortcuts']), window.shortcuts.commands)[0]
        if 'hidden_sets' in raw:
            names = raw['hidden_sets']
            if not isinstance(names, list) or len(names) > 500 or not all(isinstance(n, str) for n in names):
                raise bad
            profile['hidden_sets'] = [n[:200] for n in names]
        if 'panes' in raw:
            shape = arrangement.check(raw['panes'])
            _without_files(shape)
            profile['panes'] = json.dumps(shape)
        return _name(raw['name']), profile
    except (KeyError, TypeError, UnicodeDecodeError, RecursionError, OverflowError):
        raise bad from None
    except json.JSONDecodeError:
        raise bad from None


def install(window, view):
    menu = view.addMenu('Workspace')

    def store(name, profile):
        profiles = dict(window.prefs.get('workspaces', {}))
        if name not in profiles and len(profiles) >= MAX_PROFILES:
            return W.QMessageBox.information(window, 'Workspace', 'Remove a layout first; there are too many.')
        if name in profiles and W.QMessageBox.question(window, 'Workspace', 'Replace this layout?') != W.QMessageBox.Yes:
            return
        profiles[name] = profile
        window.prefs.set('workspaces', profiles)

    def ask(title, text=''):
        name, ok = W.QInputDialog.getText(window, title, 'Layout name:', *((W.QLineEdit.Normal, text) if text else ()))
        if not ok or not name.strip():
            return None
        try:
            return _name(name)
        except ValueError as e:
            W.QMessageBox.information(window, 'Workspace', str(e).capitalize() + '.')

    def save():
        if name := ask('Save workspace'):
            store(name, capture(window))

    def remove(name):
        profiles = dict(window.prefs.get('workspaces', {}))
        profiles.pop(name, None)
        window.prefs.set('workspaces', profiles)

    def rename(old):
        new = ask('Rename layout', old)
        profiles = dict(window.prefs.get('workspaces', {}))
        if not new or new == old or old not in profiles:
            return
        if new in profiles:
            return W.QMessageBox.information(window, 'Workspace', 'There is already a layout with that name.')
        profiles[new] = profiles.pop(old)
        window.prefs.set('workspaces', profiles)

    def export_to(name):
        path, _ = W.QFileDialog.getSaveFileName(window, 'Export layout', '', _FILTER)
        if path:
            path = save_name(window, path, '.orprofile')
            if not path:
                return
            try:
                export(window, name, path)
            except (OSError, KeyError) as e:
                W.QMessageBox.warning(window, 'Workspace', str(e))

    def import_from():
        path, _ = W.QFileDialog.getOpenFileName(window, 'Import layout', '', _FILTER)
        if not path:
            return
        try:
            name, profile = read(window, path)
        except (OSError, ValueError) as e:
            return W.QMessageBox.warning(window, 'Workspace', str(e))
        store(name, profile)

    def refresh():
        menu.clear()
        profiles = window.prefs.get('workspaces', {})
        current = window.prefs.get('profile')
        for name in [*LAYOUTS, *sorted(profiles)]:
            action = window._act(menu, name.replace('&', '&&'), lambda n=name: apply(window, n))
            action.setCheckable(True)
            action.setChecked(name == current)
        menu.addSeparator()
        window._act(menu, 'Save current layout…', save)
        window._act(menu, 'Import layout…', import_from)
        if profiles:
            for title, fn in (('Rename layout', rename), ('Export layout', export_to), ('Remove layout', remove)):
                sub = menu.addMenu(title)
                for name in sorted(profiles):
                    window._act(sub, name.replace('&', '&&'), lambda n=name, f=fn: f(n))

    menu.aboutToShow.connect(refresh)
