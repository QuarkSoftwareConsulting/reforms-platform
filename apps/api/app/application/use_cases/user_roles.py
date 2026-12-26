"""Gestion de roles y directorio de usuarios del admin.

El rol vive en `users.role`: el claim de Firebase solo crea el primer admin
(`SyncUserFromIdentity`). Asi un cambio de rol surte efecto en la siguiente
peticion, sin esperar a que caduque el token del usuario.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from app.application.dto import (
    AdminUserItem,
    AdminUserListResult,
    RoleChangeResult,
    UserCounts,
)
from app.application.ports import (
    AdminUserFilters,
    ClockPort,
    IdGeneratorPort,
    ProfessionalAccountRepositoryPort,
    ProfessionalRepositoryPort,
    UnitOfWork,
    UserRepositoryPort,
)
from app.application.use_cases.admin_operations import BUSINESS_TIMEZONE, MAX_PAGE_SIZE, day_start
from app.domain.exceptions import LastAdminError, UserNotFoundError, ValidationError
from app.domain.models import User, UserRole, UserRoleEvent, VerificationStatus


@dataclass(slots=True)
class ChangeUserRole:
    """Da o quita el rol de admin, dejando constancia de quien lo hizo."""

    users: UserRepositoryPort
    clock: ClockPort
    ids: IdGeneratorPort
    uow: UnitOfWork

    async def execute(
        self,
        *,
        user_id: UUID,
        role: UserRole,
        actor_user_id: UUID | None,
        note: str | None = None,
    ) -> RoleChangeResult:
        """`actor_user_id=None` lo hace el sistema (la CLI de bootstrap)."""
        async with self.uow:
            current = await self.users.get(user_id)
            if current is None:
                raise UserNotFoundError()
            # Degradar a un admin bloquea a TODOS los admins antes que la fila objetivo:
            # con solo la objetivo, dos admins degradandose a la vez dejarian cero.
            # Se hace en cualquier peticion que quite el rol, no solo si `current` era
            # admin: lo pueden promover entre la lectura y el bloqueo, y bloquear a los
            # admins despues de su fila invertiria el orden (interbloqueo en Postgres).
            other_admins: list[UUID] | None = None
            if role is not UserRole.ADMIN:
                other_admins = await self.users.lock_admins()
            user = await self.users.get_for_update(user_id)
            if user is None:
                raise UserNotFoundError()
            event = user.change_role(
                role,
                actor_user_id=actor_user_id,
                event_id=self.ids.new_id(),
                at=self.clock.now(),
                note=note,
            )
            if event is None:
                return RoleChangeResult(user=user, event=None)
            if event.from_role is UserRole.ADMIN:
                # Quitar el rol a un admin siempre llega con los admins ya bloqueados; si
                # no, `[]` hace que se niegue: ante la duda, no se deja sin admin.
                remaining = [a for a in other_admins or [] if a != user.id]
                if not remaining:
                    raise LastAdminError()
            await self.users.add_role_event(event)
            return RoleChangeResult(user=await self.users.update(user), event=event)


@dataclass(slots=True)
class ListUserRoleEvents:
    """Historial de roles de un usuario, del mas reciente al mas antiguo."""

    users: UserRepositoryPort

    async def execute(self, user_id: UUID) -> list[UserRoleEvent]:
        if await self.users.get(user_id) is None:
            raise UserNotFoundError()
        return await self.users.list_role_events(user_id)


@dataclass(slots=True)
class ListAdminUsers:
    """Directorio de usuarios con el resumen de su perfil profesional, si lo tienen."""

    users: UserRepositoryPort
    professionals: ProfessionalRepositoryPort
    accounts: ProfessionalAccountRepositoryPort
    clock: ClockPort

    async def execute(self, filters: AdminUserFilters) -> AdminUserListResult:
        normalized = AdminUserFilters(
            query=filters.query.strip() if filters.query and filters.query.strip() else None,
            role=filters.role,
            verification_status=filters.verification_status,
            created_from=filters.created_from,
            created_to=filters.created_to,
            limit=min(max(filters.limit, 1), MAX_PAGE_SIZE),
            offset=max(filters.offset, 0),
        )
        items = await self.describe(await self.users.list_admin(normalized))
        return AdminUserListResult(
            items=items,
            total=await self.users.count_admin(normalized),
            limit=normalized.limit,
            offset=normalized.offset,
        )

    async def describe(self, users: list[User]) -> list[AdminUserItem]:
        """Une cada usuario con su perfil y su cuenta, en el mismo orden."""
        profiles = await self.professionals.get_many_by_user_ids({user.id for user in users})
        accounts = await self.accounts.get_many({profile.id for profile in profiles.values()})
        now = self.clock.now()
        items: list[AdminUserItem] = []
        for user in users:
            profile = profiles.get(user.id)
            account = accounts.get(profile.id) if profile is not None else None
            items.append(
                AdminUserItem(
                    user=user,
                    professional=profile,
                    account=account,
                    account_active=account is not None and account.is_active(now),
                )
            )
        return items


@dataclass(slots=True)
class CountAdminUsers:
    """Cuantas cuentas hay, por rol, opcionalmente dadas de alta en un rango de dias.

    Los dias se cortan en la zona del negocio, como las graficas del dashboard. El
    cliente no tiene cuenta (publica como invitado): no cuenta como usuario.
    """

    users: UserRepositoryPort
    timezone: str = BUSINESS_TIMEZONE

    async def execute(
        self,
        *,
        from_day: date | None = None,
        to_day: date | None = None,
        verification_status: VerificationStatus | None = None,
    ) -> UserCounts:
        if from_day and to_day and from_day > to_day:
            raise ValidationError("La fecha inicial debe ser anterior a la final")
        zone = ZoneInfo(self.timezone)
        base = AdminUserFilters(
            verification_status=verification_status,
            created_from=day_start(from_day, zone) if from_day else None,
            # El dia final entra entero: el limite es la medianoche siguiente, exclusiva.
            created_to=day_start(to_day + timedelta(days=1), zone) if to_day else None,
        )
        by_role = {
            role: await self.users.count_admin(replace(base, role=role)) for role in UserRole
        }
        return UserCounts(
            total=sum(by_role.values()),
            professionals=by_role[UserRole.PROFESSIONAL],
            admins=by_role[UserRole.ADMIN],
        )
