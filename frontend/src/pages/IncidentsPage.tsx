import { useState } from 'react'
import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { Segmented, Space, Table, Tag, Tooltip } from 'antd'
import type { TableProps } from 'antd'
import { fetchIncidents } from '../api/incidents.ts'
import { useCatalog } from '../hooks/useCatalog.ts'
import { IncidentStatusTag, SeverityTag } from '../components/StatusTags.tsx'
import { formatDateTime, formatDuration } from '../utils/format.ts'
import type { Incident, IncidentStatus, Severity } from '../types.ts'

type StatusFilter = 'all' | IncidentStatus
type SeverityFilter = 'all' | Severity

// Список инцидентов: каждый сбой одной строкой, сверху фильтр по статусу
export default function IncidentsPage() {
  const [filter, setFilter] = useState<StatusFilter>('all')
  const [severity, setSeverity] = useState<SeverityFilter>('all')
  // Обновляем список каждые 5 секунд: новый инцидент появляется сам, без перезагрузки
  const incidents = useQuery({ queryKey: ['incidents'], queryFn: fetchIncidents, refetchInterval: 5_000 })
  const catalog = useCatalog()

  const rows = (incidents.data ?? [])
    .filter((item) => filter === 'all' || item.status === filter)
    .filter((item) => severity === 'all' || item.severity === severity)
    .sort((a, b) => b.started_at.localeCompare(a.started_at))

  const columns: TableProps<Incident>['columns'] = [
    { title: '№', dataIndex: 'id', width: 60 },
    {
      title: 'Инцидент',
      dataIndex: 'title',
      render: (title: string, incident) => <Link to={`/incidents/${incident.id}`}>{title}</Link>,
    },
    {
      title: 'Статус',
      dataIndex: 'status',
      render: (status: IncidentStatus) => <IncidentStatusTag status={status} />,
    },
    {
      title: 'Важность',
      dataIndex: 'severity',
      render: (_, incident) => <SeverityTag severity={incident.severity} />,
    },
    {
      title: 'Первопричина',
      dataIndex: 'root_cause_id',
      render: (id: number) => catalog.resourcesById.get(id)?.name ?? '—',
    },
    {
      title: 'Исполнитель',
      dataIndex: 'assignee_id',
      render: (id: number | null) => (id ? catalog.peopleById.get(id)?.full_name : '—'),
    },
    {
      title: 'Затронутые сервисы',
      dataIndex: 'affected_service_ids',
      render: (ids: number[]) => (
        <Space size={[0, 4]} wrap>
          {ids.map((id) => (
            <Tag key={id}>{catalog.servicesById.get(id)?.name}</Tag>
          ))}
        </Space>
      ),
    },
    {
      title: 'Начало',
      dataIndex: 'started_at',
      render: (value: string) => formatDateTime(value),
    },
    {
      title: 'Длительность',
      key: 'duration',
      render: (_, incident) => formatDuration(incident.started_at, incident.resolved_at),
    },
  ]

  return (
    <>
      <h1>Инциденты</h1>
      <Space style={{ margin: '8px 0 16px' }} wrap>
        <Segmented<StatusFilter>
          value={filter}
          onChange={setFilter}
          options={[
            { label: <Tooltip title="Показать все инциденты">Все</Tooltip>, value: 'all' },
            { label: <Tooltip title="Сбой есть, его ещё не взяли">Открытые</Tooltip>, value: 'open' },
            { label: <Tooltip title="Инженер уже разбирает">В работе</Tooltip>, value: 'in_progress' },
            { label: <Tooltip title="Сбой устранён">Закрытые</Tooltip>, value: 'resolved' },
          ]}
        />
        <Segmented<SeverityFilter>
          value={severity}
          onChange={setSeverity}
          options={[
            { label: <Tooltip title="Показать инциденты любой важности">Любая важность</Tooltip>, value: 'all' },
            { label: <Tooltip title="Сервис не работает, чинить нужно сразу">Критичный сбой</Tooltip>, value: 'critical' },
            { label: <Tooltip title="Проблема есть, сервис ещё работает">Предупреждение</Tooltip>, value: 'warning' },
            { label: <Tooltip title="Низкая важность, срочно чинить не нужно">Информация</Tooltip>, value: 'info' },
          ]}
        />
      </Space>
      <Table<Incident>
        rowKey="id"
        columns={columns}
        dataSource={rows}
        loading={incidents.isPending || catalog.isPending}
        pagination={false}
      />
    </>
  )
}
