import { NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Tag } from 'antd'
import BackendStatus from './BackendStatus.tsx'
import { logout } from '../api/auth.ts'
import { useAuth } from '../hooks/useAuth.ts'
import type { Role } from '../types.ts'

// Пункты меню и кому они видны (по диаграмме вариантов использования)
const menu: { to: string; label: string; roles: Role[] }[] = [
  { to: '/incidents', label: 'Инциденты', roles: ['admin', 'engineer', 'manager'] },
  { to: '/services', label: 'Сервисы', roles: ['admin', 'engineer', 'manager', 'subscriber'] },
  { to: '/catalog', label: 'Каталог', roles: ['admin', 'engineer', 'manager'] },
  { to: '/subscriptions', label: 'Подписки', roles: ['engineer', 'manager'] },
]

// Общий каркас всех страниц: меню слева, шапка сверху,
// а на место <Outlet /> подставляется текущая страница.
export default function Layout() {
  const { me } = useAuth()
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
              {item.label}
            </NavLink>
          ))}
          {/* Администратор управляет пользователями, ролями и каталогом в админке Django */}
          {me?.role === 'admin' && (
            <a className="sidebar__link" href="/admin/" target="_blank" rel="noreferrer">
              Администрирование ↗
            </a>
          )}
        </nav>
      </aside>

      <div className="main">
        <header className="header">
          {/* Данные приходят с бэкенда, но в базе пока тестовый каталог — честно показываем это */}
          <Tag color="gold">Тестовые данные</Tag>
          <BackendStatus />
          {me && (
            <span className="header__user">
              {me.full_name}
              <Tag>{me.role_label}</Tag>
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
