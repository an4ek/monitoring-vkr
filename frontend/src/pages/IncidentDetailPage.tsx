import { Link, useParams } from 'react-router'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Col, Descriptions, Input, Modal, Result, Row, Space, Spin, Table, Tag, Timeline, Tooltip } from 'antd'
import type { TableProps } from 'antd'
import { closeIncident, fetchIncident, fetchIncidentEvents, takeIncident } from '../api/incidents.ts'
import { useAuth } from '../hooks/useAuth.ts'
import { useCatalog } from '../hooks/useCatalog.ts'
import { CIStatusTag, IncidentStatusTag, ParseStatusTag, ServiceStatusTag, SeverityTag } from '../components/StatusTags.tsx'
import { formatDateTime, formatDuration, formatTime } from '../utils/format.ts'
import { resourceTypeLabels, sourceLabels } from '../utils/labels.ts'
import type { MonitoringEvent, Severity } from '../types.ts'

// Карточка инцидента: главное — что сломалось первым (первопричина)
// и какие события и сервисы пострадали из-за этого (следствия).
export default function IncidentDetailPage() {
  const id = Number(useParams().id)
  const incident = useQuery({
    queryKey: ['incident', id],
    queryFn: () => fetchIncident(id),
    retry: false, // если инцидента нет, сразу показываем «не найден», без повторных попыток
    refetchInterval: 5_000, // новые события и смена первопричины видны сразу
  })
  const events = useQuery({ queryKey: ['events', id], queryFn: () => fetchIncidentEvents(id), refetchInterval: 5_000 })
  const catalog = useCatalog()

  // Кнопки «Взять в работу» и «Закрыть»
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const { isEngineer } = useAuth()
  const [closeOpen, setCloseOpen] = useState(false)
  const [comment, setComment] = useState('')

  const onDone = (text: string) => {
    message.success(text)
    queryClient.invalidateQueries({ queryKey: ['incident', id] })
    queryClient.invalidateQueries({ queryKey: ['incidents'] })
  }
  const take = useMutation({
    mutationFn: () => takeIncident(id),
    onSuccess: () => onDone('Инцидент взят в работу'),
    onError: (error) => message.error(error.message),
  })
  const close = useMutation({
    mutationFn: () => closeIncident(id, comment),
    onSuccess: () => {
      setCloseOpen(false)
      setComment('')
      onDone('Инцидент закрыт')
    },
    onError: (error) => message.error(error.message),
  })

  if (incident.isError) {
    return (
      <Result
        status="404"
        title="Инцидент не найден"
        extra={<Link to="/incidents">К списку инцидентов</Link>}
      />
    )
  }

  if (incident.isPending || catalog.isPending) {
    return <Spin />
  }

  const data = incident.data
  const rootCause = catalog.resourcesById.get(data.root_cause_id)
  const responsible = catalog.peopleById.get(data.responsible_id)
  const assignee = data.assignee_id ? catalog.peopleById.get(data.assignee_id) : undefined
  const closedBy = data.closed_by_id ? catalog.peopleById.get(data.closed_by_id) : undefined

  const eventColumns: TableProps<MonitoringEvent>['columns'] = [
    { title: 'Время', dataIndex: 'received_at', render: (value: string) => formatTime(value) },
    {
      title: 'Ресурс',
      dataIndex: 'resource_id',
      render: (resourceId: number) => catalog.resourcesById.get(resourceId)?.name,
    },
    { title: 'Событие', dataIndex: 'title' },
    { title: 'Источник', dataIndex: 'source', render: (source: MonitoringEvent['source']) => sourceLabels[source] },
    {
      title: 'Важность',
      dataIndex: 'severity',
      render: (severity: Severity) => <SeverityTag severity={severity} />,
    },
    {
      title: 'Роль',
      key: 'role',
      render: (_, event) =>
        event.resource_id === data.root_cause_id ? (
          <Tag color="red">Первопричина</Tag>
        ) : (
          <Tag>Следствие</Tag>
        ),
    },
    {
      title: 'Разбор',
      dataIndex: 'parse_status',
      render: (status: MonitoringEvent['parse_status'], event) =>
        status === 'ok' ? null : (
          <Space orientation="vertical" size={0}>
            <ParseStatusTag status={status} />
            {event.parse_missing.length > 0 && (
              <span className="hint">нет: {event.parse_missing.join(', ')}</span>
            )}
          </Space>
        ),
    },
    {
      title: 'Флаги',
      key: 'flags',
      render: (_, event) => (
        <Space size={4} wrap>
          {event.is_flapping && <Tag color="orange">Мигает</Tag>}
          {event.status === 'suppressed' && <Tag>Подавлено ремонтом</Tag>}
        </Space>
      ),
    },
  ]

  return (
    <Space orientation="vertical" size="large" style={{ width: '100%' }}>
      <Link to="/incidents">← Все инциденты</Link>

      <div>
        <h1>
          Инцидент №{data.id}. {data.title}
        </h1>
        <Space>
          <IncidentStatusTag status={data.status} />
          <SeverityTag severity={data.severity} />
        </Space>
      </div>

      {/* Брать в работу и закрывать может только инженер, остальные роли только смотрят */}
      {data.status !== 'resolved' && isEngineer && (
        <Space>
          {data.status === 'open' && (
            <Tooltip title="Инцидент закрепляется за вами">
              <Button type="primary" loading={take.isPending} onClick={() => take.mutate()}>
                Взять в работу
              </Button>
            </Tooltip>
          )}
          <Tooltip title="Закрыть вручную, если восстановление не пришло">
            <Button onClick={() => setCloseOpen(true)}>Закрыть</Button>
          </Tooltip>
        </Space>
      )}

      <Modal
        title={`Закрыть инцидент №${data.id}`}
        open={closeOpen}
        okText="Закрыть инцидент"
        cancelText="Отмена"
        confirmLoading={close.isPending}
        onOk={() => close.mutate()}
        onCancel={() => setCloseOpen(false)}
      >
        <p>Обычно инцидент закрывается сам, когда мониторинг сообщает, что все ресурсы восстановились. Закрыть вручную нужно, если такого сообщения не будет или сбой оказался ложным.</p>
        <Input.TextArea
          rows={3}
          placeholder="Что сделано (необязательно)"
          value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
      </Modal>

      {rootCause && (
        <Alert
          type="error"
          showIcon
          title={`Первопричина: ${rootCause.name} — ${rootCause.description}`}
          description={
            <Space orientation="vertical" size={2}>
              <span>
                {resourceTypeLabels[rootCause.type]}. Остальные события в инциденте — следствия этого сбоя.
              </span>
              <Space>
                Состояние ресурса: <CIStatusTag status={rootCause.current_status} />
              </Space>
            </Space>
          }
        />
      )}

      {data.hints.length > 0 && (
        <Card title="Подсказки по действиям">
          <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
            {data.hints.map((hint) => (
              <div key={hint.id}>
                <Space>
                  <strong>{hint.title}</strong>
                  {hint.severity_hint && <SeverityTag severity={hint.severity_hint} />}
                </Space>
                <div style={{ whiteSpace: 'pre-line' }}>{hint.steps}</div>
              </div>
            ))}
          </Space>
        </Card>
      )}

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={14}>
          <Card title="Сведения">
            <Descriptions
              column={1}
              items={[
                { label: 'Ответственный', children: responsible?.full_name ?? '—' },
                { label: 'Контакты', children: responsible ? `${responsible.mattermost}, ${responsible.email}` : '—' },
                { label: 'Взял в работу', children: assignee?.full_name ?? 'пока никто' },
                ...(data.status === 'resolved'
                  ? [{ label: 'Закрыл', children: closedBy?.full_name ?? 'закрыт автоматически' }]
                  : []),
                { label: 'Начало', children: formatDateTime(data.started_at) },
                { label: 'Длительность', children: formatDuration(data.started_at, data.resolved_at) },
                {
                  label: 'Инструкция',
                  children: rootCause ? (
                    <a href={rootCause.runbook_url} target="_blank" rel="noreferrer">
                      {rootCause.runbook_url}
                    </a>
                  ) : (
                    '—'
                  ),
                },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card title="Затронутые сервисы">
            <Space orientation="vertical">
              {data.affected_service_ids.map((serviceId) => {
                const service = catalog.servicesById.get(serviceId)
                if (!service) return null
                return (
                  <Space key={service.id}>
                    <span>{service.name}</span>
                    <ServiceStatusTag status={service.status} />
                  </Space>
                )
              })}
            </Space>
          </Card>
        </Col>
      </Row>

      <Card title={`События (${events.data?.length ?? 0})`}>
        <Table<MonitoringEvent>
          rowKey="id"
          columns={eventColumns}
          dataSource={events.data ?? []}
          loading={events.isPending}
          pagination={false}
          size="small"
        />
      </Card>

      <Card title="История">
        <Timeline
          items={data.history.map((item) => ({
            content: (
              <>
                <div className="hint">{formatDateTime(item.at)}</div>
                {item.text}
              </>
            ),
          }))}
        />
      </Card>
    </Space>
  )
}
