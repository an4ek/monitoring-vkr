import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { Table } from 'antd'
import type { TableProps } from 'antd'
import { fetchIncidents } from '../api/incidents.ts'
import { useCatalog } from '../hooks/useCatalog.ts'
import { ServiceStatusTag } from '../components/StatusTags.tsx'
import { formatPercent } from '../utils/format.ts'
import type { Service } from '../types.ts'

// Отчёт руководителя: доступность сервисов и незакрытые инциденты.
export default function ReportsPage() {
  const catalog = useCatalog()
  const incidents = useQuery({ queryKey: ['incidents'], queryFn: fetchIncidents })

  const open = (incidents.data ?? []).filter((item) => item.status !== 'resolved')

  const columns: TableProps<Service>['columns'] = [
    { title: 'Сервис', dataIndex: 'name' },
    {
      title: 'Состояние',
      dataIndex: 'status',
      render: (status: Service['status']) => <ServiceStatusTag status={status} />,
    },
    {
      title: 'Доступность за 30 дней',
      dataIndex: 'availability',
      render: (value: number, service) => (
        <span style={{ color: value < service.slo_target ? '#c62828' : undefined }}>
          {formatPercent(value)}
        </span>
      ),
    },
    {
      title: 'Цель',
      dataIndex: 'slo_target',
      render: (value: number) => formatPercent(value),
    },
    {
      title: 'Открытые инциденты',
      key: 'open',
      render: (_, service) => {
        const rows = open.filter((item) => item.affected_service_ids.includes(service.id))
        if (rows.length === 0) return 'нет'
        return rows.map((item) => (
          <div key={item.id}>
            <Link to={`/incidents/${item.id}`}>№{item.id}. {item.title}</Link>
          </div>
        ))
      },
    },
  ]

  return (
    <>
      <h1>Отчёт</h1>
      <p className="hint">Доступность сервисов за 30 дней и инциденты, которые ещё не закрыты.</p>
      <Table<Service>
        rowKey="id"
        columns={columns}
        dataSource={catalog.services}
        loading={catalog.isPending || incidents.isPending}
        pagination={false}
        style={{ marginTop: 16 }}
      />
    </>
  )
}
