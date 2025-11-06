from aiogram.fsm.state import StatesGroup, State

class AccountStates(StatesGroup):
    SHOW_ACCOUNTS_MENU      = State()
    ADD_WAIT_NAME           = State()
    ADD_WAIT_TOKEN          = State()
    EDIT_CHOOSE_ACCOUNT     = State()
    EDIT_CHOOSE_FIELD       = State()
    EDIT_WAIT_NEW_NAME      = State()
    EDIT_WAIT_NEW_TOKEN     = State()
    DELETE_CHOOSE_ACCOUNT   = State()
    DELETE_CONFIRM          = State()
    CHOOSE_ACCOUNT_FOR_WORK = State()
