"""Local CN main-campaign hold after the exact materials-cap sortie warning."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from module.base.button import Button
from module.config import server
from module.handler.assets import AUTO_SEARCH_MENU_CONTINUE, AUTO_SEARCH_MENU_EXIT, IN_MAP, POPUP_CANCEL, POPUP_CONFIRM
from module.logger import logger
from module.map.assets import WITHDRAW
from module.ui.assets import GOTO_MAIN
from module.ui.page import (page_academy, page_campaign, page_campaign_menu, page_commission,
                            page_main, page_main_white, page_reward, page_tactical)
from module.webui.local_recovery import atomic_json

TASKS = ('Main', 'Main2', 'Main3')
DIRECTORY = Path(__file__).resolve().parents[2] / 'config/local-recovery'
RECHECK_MINUTES = 30
DEFAULT_SAFE_LINE = 530000


class MaterialCapExitBlocked(Exception):
    """Stop dispatch when the game cannot be returned to a known safe screen."""


def asset(name, area, click=None):
    return Button(area, (0, 0, 0), click or area,
                  file='./assets/cn/material_cap/' + name + '.png', name=name)


TITLE = asset('CAP_TITLE', (351, 171, 567, 220))
BODY = asset('CAP_BODY', (350, 312, 929, 376))
CANCEL = asset('CAP_CANCEL', (450, 495, 530, 533))
COIN = asset('COIN_ICON', (655, 20, 686, 53))
OFFSET = (2, 2)


def enabled(config, device):
    return (server.server == 'cn' and config.config_name == 'alas'
            and getattr(device, 'package', None) == 'com.bilibili.azurlane')


def material_warning(image):
    return (image is not None and image.shape[:2] == (720, 1280)
            and TITLE.match(image, offset=OFFSET, similarity=.93)
            and BODY.match_luma(image, offset=OFFSET, similarity=.92)
            and CANCEL.match(image, offset=OFFSET, similarity=.92))


class MaterialCap:
    def __init__(self, directory=DIRECTORY):
        self.path = directory / 'material-cap-alas.json'
        self.policy = directory / 'material-cap-alas-policy.json'
        try:
            self.data = json.loads(self.path.read_text())
            if (not isinstance(self.data, dict) or self.data.get('schema') != 1
                    or not isinstance(self.data.get('holds'), dict)
                    or any(key not in TASKS or not isinstance(value, dict)
                           or type(value.get('exit_pending')) is not bool
                           for key, value in self.data['holds'].items())):
                raise ValueError('invalid holds')
        except FileNotFoundError:
            self.data = {'schema': 1, 'holds': {}}
        except (OSError, ValueError) as exc:
            raise MaterialCapExitBlocked('cannot read material-cap recovery state') from exc

    @property
    def holds(self):
        return self.data['holds']

    def save(self):
        try:
            atomic_json(self.path, self.data)
        except OSError as exc:
            raise MaterialCapExitBlocked('cannot save material-cap recovery state') from exc

    def safe_line(self):
        try:
            line = json.loads(self.policy.read_text())['safe_line']
        except FileNotFoundError:
            return DEFAULT_SAFE_LINE
        if type(line) is not int or not 1 <= line <= 9999999:
            raise ValueError('invalid material safe line')
        return line

    def defer(self, config, task, reason):
        until = (datetime.now() + timedelta(minutes=RECHECK_MINUTES)).replace(microsecond=0)
        self.holds[task] = {'exit_pending': False, 'reason': reason, 'review_at': until.isoformat()}
        self.save()
        config.task_delay(target=until, task=task)
        logger.info(f'Material cap: {task} held until {until}. {reason}')

    def recover_exit(self, ui, task):
        try:
            return_to_safe_page(ui)
            self.defer(ui.config, task, 'sortie cancelled after verified materials-cap warning')
        except MaterialCapExitBlocked:
            raise
        except (Exception, SystemExit) as exc:
            raise MaterialCapExitBlocked('could not complete the safe exit after cancelling') from exc

    def cancel_warning(self, ui, task):
        self.holds[task] = {'exit_pending': True}
        self.save()
        logger.warning(f'Material cap: {task} sortie warning verified, cancelling')
        self.recover_exit(ui, task)

    def allow(self, ui_factory, config, task):
        entry = self.holds.get(task)
        if entry is None:
            return True
        if entry['exit_pending']:
            raise MaterialCapExitBlocked('previous exit has not been verified')
        try:
            review_at = datetime.fromisoformat(entry['review_at'])
        except (ValueError, KeyError, TypeError):
            self.defer(config, task, 'missing or invalid review time')
            return False
        if datetime.now() < review_at:
            config.task_delay(target=review_at, task=task)
            return False
        try:
            line = self.safe_line()
            ui = ui_factory()
            if not enabled(config, ui.device):
                return True
            balance = read_balance(ui)
        except (Exception, SystemExit) as exc:
            # Bad OCR/model/device input must never release the hold or queue Restart.
            self.defer(config, task, f'balance unavailable ({type(exc).__name__})')
            return False
        if balance is None or balance >= line:
            reason = 'balance not reliably readable' if balance is None else f'balance {balance} at or above {line}'
            self.defer(config, task, reason)
            return False
        del self.holds[task]
        self.save()
        logger.info(f'Material cap: {task} released, balance {balance} below {line}')
        return True


def withdrawal_confirm(ui):
    # Only called after this guard clicked the map's verified Retreat button.
    # The normal generic confirmation helper would also accept other dialogs.
    if not (ui.appear(POPUP_CANCEL, offset=(3, 30))
            and ui.appear(POPUP_CONFIRM, offset=(3, 30))):
        return False
    from module.ocr.ocr import Ocr
    text = Ocr((349, 306, 930, 377), lang='cnocr', name='WITHDRAWAL_TEXT').ocr(ui.device.image)
    text = re.sub(r'[\s，。！？、,.!?]', '', text)
    if not re.fullmatch(r'(?:是否|确定要|确认|确定)(?:从当前关卡)?撤退(?:吗)?', text):
        return False
    ui.device.click(POPUP_CONFIRM)
    return True


def return_to_safe_page(ui):
    device = ui.device
    device.stuck_record_clear()
    device.click_record_clear()
    actions = set()
    for _ in range(24):
        if material_warning(device.image):
            if 'cancel' not in actions:
                device.click(CANCEL)
                actions.add('cancel')
        elif home_verified(ui, device.image):
            return
        elif ui.appear(TITLE, offset=OFFSET, similarity=.90):
            # A different dialog may have the same title and Cancel/Confirm controls.
            if 'withdraw' in actions and 'reviewed-withdrawal' not in actions:
                actions.add('reviewed-withdrawal')
                withdrawal_confirm(ui)
        elif (ui.appear(page_campaign.check_button, offset=(12, 12), similarity=.91)
              or ui.appear(page_campaign_menu.check_button, offset=(12, 12), similarity=.91)):
            if 'home' not in actions and ui.appear(GOTO_MAIN, offset=(12, 12), similarity=.91):
                device.click(GOTO_MAIN)
                actions.add('home')
        elif (ui.appear(AUTO_SEARCH_MENU_CONTINUE, offset=(35, 25), similarity=.91)
              and ui.appear(AUTO_SEARCH_MENU_EXIT, offset=(35, 25), similarity=.91)):
            if 'exit' not in actions:
                device.click(AUTO_SEARCH_MENU_EXIT)
                actions.add('exit')
        elif ui.appear(IN_MAP) and ui.appear(WITHDRAW, offset=(12, 12), similarity=.91):
            if 'withdraw' not in actions:
                device.click(WITHDRAW)
                actions.add('withdraw')
        device.sleep(.4)
        device.screenshot()
    raise MaterialCapExitBlocked('exit from material-cap dialog could not be safely verified')


def home_verified(ui, image):
    return (image.shape[:2] == (720, 1280)
            and ui.appear(page_main_white.check_button, offset=(5, 5), similarity=.90)
            and COIN.match(image, offset=OFFSET, similarity=.88)
            and not ui.appear(TITLE, offset=OFFSET, similarity=.90))


def balance_home(ui):
    image = ui.device.screenshot()
    if home_verified(ui, image):
        return True
    if ui.appear(TITLE, offset=OFFSET, similarity=.90):
        return False
    # When a preceding job left a familiar page, use only its verified direct home link.
    for page in (page_campaign, page_campaign_menu, page_commission, page_reward,
                 page_tactical, page_academy):
        button = page.links.get(page_main) or page.links.get(page_main_white)
        if (button and ui.appear(page.check_button, offset=(12, 12), similarity=.93)
                and ui.appear(button, offset=(12, 12), similarity=.93)):
            ui.device.click(button)
            for _ in range(5):
                ui.device.sleep(.35)
                if home_verified(ui, ui.device.screenshot()):
                    return True
            break
    return False


def read_balance(ui):
    from module.ocr.ocr import Ocr
    from module.shipyard.assets import MAIN_OCR_COIN
    ocr = Ocr(MAIN_OCR_COIN, name='MATERIAL_CAP_BALANCE', alphabet='0123456789')
    alternate = Ocr((712, 24, 780, 48), name='MATERIAL_CAP_BALANCE_CHECK',
                    alphabet='0123456789', threshold=100)
    if not balance_home(ui):
        return None
    readings = []
    for attempt in range(3):
        if attempt:
            ui.device.sleep(.35)
        image = ui.device.screenshot() if attempt else ui.device.image
        if not home_verified(ui, image):
            return None
        text = ocr.ocr(image)
        if not re.fullmatch(r'(?:0|[1-9][0-9]{0,6})', text) or alternate.ocr(image) != text:
            return None
        readings.append(int(text))
    return readings[0] if len(set(readings)) == 1 else None
