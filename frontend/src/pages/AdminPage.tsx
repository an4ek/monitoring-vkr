import { Link } from 'react-router'
import { Card, Col, Row } from 'antd'

const cards: { title: string; text: string; to?: string; href?: string }[] = [
  {
    title: 'Зависимости между ресурсами',
    text: 'Какой ресурс от какого зависит. По этим связям система ищет первопричину сбоя.',
    to: '/catalog',
  },
  {
    title: 'Импорт каталога из файла',
    text: 'Загрузить ресурсы, сервисы и связи из файла, а не вводить их по одному.',
  },
  {
    title: 'Ответственные',
    text: 'У каждого ресурса и сервиса есть ответственный. Назначает его руководитель в каталоге и на карточке сервиса.',
    to: '/catalog',
  },
  {
    title: 'Пользователи и роли',
    text: 'Учётные записи и роли: администратор, инженер, руководитель, подписчик.',
    href: '/admin/',
  },
  {
    title: 'Источники мониторинга',
    text: 'Подключение Zabbix: события приходят на сайт по вебхуку.',
  },
  {
    title: 'Ввод устройств и ремонтные работы',
    text: 'Плановый ввод ресурса и окно ремонта, чтобы на это время не открывать инцидент.',
  },
]

// Функции администратора с диаграммы вариантов использования, одним списком.
export default function AdminPage() {
  return (
    <>
      <h1>Администрирование</h1>
      <p className="hint">Действия администратора по диаграмме вариантов использования.</p>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {cards.map((card) => (
          <Col key={card.title} xs={24} md={12}>
            <Card title={card.title} style={{ height: '100%' }}>
              <p className="hint" style={{ marginBottom: card.to || card.href ? 12 : 0 }}>
                {card.text}
              </p>
              {card.to && <Link to={card.to}>Открыть каталог</Link>}
              {card.href && (
                <a href={card.href} target="_blank" rel="noreferrer">
                  Открыть
                </a>
              )}
            </Card>
          </Col>
        ))}
      </Row>
    </>
  )
}
