from aiogram.fsm.state import StatesGroup, State

class AuthStates(StatesGroup):
    WAIT_INVITE_CODE_NEW   = State()
    WAIT_LOGIN_NEW         = State()
    WAIT_PASSWORD_NEW      = State()

    WAIT_LOGIN_EXISTING    = State()
    WAIT_PASSWORD_EXISTING = State()
