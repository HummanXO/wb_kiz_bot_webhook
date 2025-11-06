from aiogram.fsm.state import StatesGroup, State


class Steps(StatesGroup):
    waiting_token   = State()
    waiting_excel   = State()
    maybe_dict      = State()
    collecting_kiz  = State()
    confirm_print   = State()
