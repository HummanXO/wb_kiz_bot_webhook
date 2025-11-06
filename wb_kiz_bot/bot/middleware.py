from aiogram import BaseMiddleware
from aiogram.types import Message
from typing import Any, Callable, Dict, Awaitable

from ..db import get_active_session, update_last_seen
from .auth_states import AuthStates


class AuthMiddleware(BaseMiddleware):
    def __init__(self, is_protected: Callable[[Message], bool]) -> None:
        super().__init__()
        self.is_protected = is_protected

    async def __call__(self, handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]], event: Message, data: Dict[str, Any]) -> Any:
        telegram_user_id = event.from_user.id if event.from_user else None
        if telegram_user_id is None:
            return await handler(event, data)

        # Allow auth/registration states without session check
        state = data.get("state")
        if state:
            try:
                current_state = await state.get_state()
                # Check if we're in any auth state
                if current_state:
                    state_str = str(current_state)
                    if any(x in state_str for x in ["WAIT_INVITE_CODE_NEW", "WAIT_LOGIN_NEW", "WAIT_PASSWORD_NEW", 
                                                     "WAIT_LOGIN_EXISTING", "WAIT_PASSWORD_EXISTING"]):
                        return await handler(event, data)
            except Exception:
                pass

        if not self.is_protected(event):
            return await handler(event, data)

        sess = get_active_session(telegram_user_id)
        if not sess or not sess["is_active"]:
            await event.answer("Доступ запрещён. Сначала авторизуйся.")
            return

        update_last_seen(telegram_user_id)
        return await handler(event, data)
