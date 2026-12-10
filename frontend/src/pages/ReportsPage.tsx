import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { Card, Col, Row, Segmented, Table } from 'antd'
import type { TableProps } from 'antd'
import { fetchIncidents } from '../api/incidents.ts'
import { useCatalog } from '../hooks/useCatalog.ts'
import { formatPercent } from '../utils/format.ts'
import type { Incident, Service } from '../types.ts'

const PERIODS = [7, 30, 90] as const
type PeriodDays = (typeof PERIODS)[number]

type RowData = {
  service: Service
  incidents: Incident[]
  downtimeMinutes: number
  availability: number
}

function windowStart(days: PeriodDays) {
  const from = new Date()
  from.setDate(from.getDate() - days)
  return from
}

// Минуты инцидента, которые попали в выбранный период. Пересечения не считаются дважды.
function downtimeMinutes(incidents: Incident[], from: Date, to: Date) {
  const ranges = incidents
    .map((item) => {
      const start = Math.max(new Date(item.started_at).getTime(), from.getTime())
      const end = Math.min(item.resolved_at ? new Date(item.resolved_at).getTime() : to.getTime(), to.getTime())
      return { start, end }
    })
    .filter((item) => item.end > item.start)
    .sort((a, b) => a.start - b.start)

  let total = 0
  let cursor = 0
  for (const range of ranges) {
    const start = Math.max(range.start, cursor)
    if (range.end > start) {
      total += range.end - start
      cursor = range.end
    }
  }
  return Math.round(total / 60000)
}

function formatMinutes(minutes: number) {
  if (minutes < 60) return `${minutes} мин`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} ч ${minutes % 60} мин`
  return `${Math.floor(hours / 24)} д ${hours % 24} ч`
}

// Отчёт руководителя: доступность за выбранный период, по длительности инцидентов.
export default function ReportsPage() {
  const [days, setDays] = useState<PeriodDays>(30)
  const catalog = useCatalog()
  const incidents = useQuery({ queryKey: ['incidents'], queryFn: fetchIncidents })

  const rows = useMemo(() => {
    const to = new Date()
    const from = windowStart(days)
    const periodMinutes = days * 24 * 60
    return catalog.services
      .map((service): RowData => {
        const related = (incidents.data ?? []).filter(
          (item) =>
            item.affected_service_ids.includes(service.id) &&
            new Date(item.started_at).getTime() < to.getTime() &&
            (item.resolved_at ? new Date(item.resolved_at).getTime() : to.getTime()) > from.getTime(),
        )
        const downtime = downtimeMinutes(related, from, to)
        return {
          service,
          incidents: related,
          downtimeMinutes: downtime,
          availability: Math.max(0, ((periodMinutes - downtime) / periodMinutes) * 100),
        }
      })
      .sort((a, b) => a.availability - b.availability)
  }, [catalog.services, days, incidents.data])

  const below = rows.filter((row) => row.availability < row.service.slo_target)
  const incidentCount = new Set(rows.flatMap((row) => row.incidents.map((item) => item.id))).size
  const downtime = rows.reduce((sum, row) => sum + row.downtimeMinutes, 0)

  const columns: TableProps<RowData>['columns'] = [
    { title: 'Сервис', dataIndex: ['service', 'name'] },
    {
      title: 'Инцидентов',
      render: (_, row) => row.incidents.length,
    },
    {
      title: 'Простой',
      render: (_, row) => (row.downtimeMinutes === 0 ? 'не было' : formatMinutes(row.downtimeMinutes)),
    },
    {
      title: 'Доступность',
      render: (_, row) => (
        <span style={{ color: row.availability < row.service.slo_target ? '#c62828' : undefined }}>
          {formatPercent(row.availability)}
        </span>
      ),
    },
    {
      title: 'Цель',
      render: (_, row) => formatPercent(row.service.slo_target),
    },
    {
      title: 'Что случилось',
      render: (_, row) =>
        row.incidents.length === 0
          ? 'сбоев не было'
          : row.incidents.map((item) => (
              <div key={item.id}>
                <Link to={`/incidents/${item.id}`}>№{item.id}. {item.title}</Link>
              </div>
            )),
    },
  ]

  return (
    <>
      <h1>Отчёт о доступности</h1>
      <p className="hint">
        За выбранные дни доступность считается по времени инцидентов. Сначала идут сервисы, которые сильнее всего не дотянули до цели.
      </p>
      <Segmented<PeriodDays>
        value={days}
        onChange={setDays}
        options={PERIODS.map((value) => ({ label: `${value} дней`, value }))}
        style={{ marginTop: 12 }}
      />
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} md={8}>
          <Card>
            <div className="hint">Инцидентов за период</div>
            <div style={{ fontSize: 28 }}>{incidentCount}</div>
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card>
            <div className="hint">Простой сервисов</div>
            <div style={{ fontSize: 28 }}>{downtime === 0 ? 'не было' : formatMinutes(downtime)}</div>
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card>
            <div className="hint">Сервисов ниже цели</div>
            <div style={{ fontSize: 28, color: below.length > 0 ? '#c62828' : undefined }}>{below.length}</div>
          </Card>
        </Col>
      </Row>
      <Table<RowData>
        rowKey={(row) => row.service.id}
        columns={columns}
        dataSource={rows}
        loading={catalog.isPending || incidents.isPending}
        pagination={false}
        style={{ marginTop: 16 }}
      />
    </>
  )
}
