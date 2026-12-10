import { useEffect, useState } from 'react'
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Switch, Tag, Tooltip } from 'antd'
import BackendStatus from './BackendStatus.tsx'
import { logout } from '../api/auth.ts'
import { useAuth } from '../hooks/useAuth.ts'
import type { Role } from '../types.ts'

// Пункты меню и кому они видны (по диаграмме вариантов использования)
const menu: { to: string; label: string; hint: string; roles: Role[] }[] = [
  { to: '/incidents', label: 'Инциденты', hint: 'Список сбоев', roles: ['admin', 'engineer', 'manager'] },
  { to: '/services', label: 'Сервисы', hint: 'Работают ли сервисы', roles: ['admin', 'engineer', 'manager', 'subscriber'] },
  { to: '/catalog', label: 'Каталог', hint: 'Ресурсы, связи и ответственные', roles: ['admin', 'engineer', 'manager'] },
  { to: '/subscriptions', label: 'Подписки', hint: 'О каких сервисах писать', roles: ['engineer', 'manager', 'subscriber'] },
  { to: '/reports', label: 'Отчёт', hint: 'Доступность за выбранный период', roles: ['manager'] },
]

// Общий каркас всех страниц: меню слева, шапка сверху,
// а на место <Outlet /> подставляется текущая страница.
const TOOLTIPS_KEY = 'tooltips-enabled'

export default function Layout() {
  const { me } = useAuth()
  const [tooltips, setTooltips] = useState(() => localStorage.getItem(TOOLTIPS_KEY) !== '0')

  useEffect(() => {
    document.documentElement.classList.toggle('tooltips-off', !tooltips)
    localStorage.setItem(TOOLTIPS_KEY, tooltips ? '1' : '0')
  }, [tooltips])
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const visible = menu.filter((item) => me && item.roles.includes(me.role))
  const allowed = visible.some((item) => location.pathname === item.to || location.pathname.startsWith(`${item.to}/`))

  const onLogout = async () => {
    await logout().catch(() => undefined)
    queryClient.clear() // стираем данные из памяти страницы
    navigate('/login', { replace: true })
  }

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="sidebar__logo">Мониторинг</div>
        <nav className="sidebar__nav">
          {visible.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                isActive ? 'sidebar__link sidebar__link--active' : 'sidebar__link'
              }
            >
              <Tooltip title={item.hint}>{item.label}</Tooltip>
            </NavLink>
          ))}
          {/* Администратор управляет пользователями, ролями и каталогом в админке Django */}
          {me?.role === 'admin' && (
            <Tooltip title="Пользователи и роли">
              <a className="sidebar__link" href="/admin/" target="_blank" rel="noreferrer">
                Администрирование ↗
              </a>
            </Tooltip>
          )}
        </nav>
      </aside>

      <div className="main">
        <header className="header">
          {/* Данные приходят с бэкенда, но в базе пока тестовый каталог — честно показываем это */}
          <Tooltip title="Каталог учебный, это не сеть заказчика">
            <Tag color="gold">Тестовые данные</Tag>
          </Tooltip>
          <BackendStatus />
          <label className="header__tooltips">
            <Switch size="small" checked={tooltips} onChange={setTooltips} />
            Подсказки
          </label>
          {me && (
            <span className="header__user">
              {me.full_name}
              <Tooltip title="Ваша роль в системе">
                <Tag>{me.role_label}</Tag>
              </Tooltip>
              <Button size="small" onClick={onLogout}>
                Выйти
              </Button>
            </span>
          )}
        </header>
        <main className="content">
          {me && !allowed && visible[0] ? <Navigate to={visible[0].to} replace /> : <Outlet />}
        </main>
      </div>
    </div>
  )
}
