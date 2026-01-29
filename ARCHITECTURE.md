# 🏗️ System Architecture - Wi-Fi Hotspot Billing System

## Overview
Complete Wi-Fi billing system using Python Flask, Paystack payments, and MikroTik router management backed by Starlink internet.

---

## 🔄 Network Flow Diagram

```
┌─────────────┐
│  STARLINK   │ (Internet Source)
│  SATELLITE  │
└──────┬──────┘
       │
       │ Internet
       ▼
┌─────────────────┐
│  MIKROTIK       │
│  ROUTER         │ (192.168.88.1)
│  - Hotspot      │
│  - DHCP Server  │
│  - API Enabled  │
└────────┬────────┘
         │
         │ LAN (192.168.88.x)
         │
    ┌────┴────┬──────────┬──────────┐
    │         │          │          │
┌───▼───┐ ┌──▼──┐   ┌───▼───┐  ┌──▼──┐
│Client1│ │Cli2 │   │Cli3   │  │...  │
│(Phone)│ │(PC) │   │(Tab)  │  │     │
└───────┘ └─────┘   └───────┘  └─────┘
    │
    │ Connects to WiFi
    ▼
┌──────────────────────────┐
│ MikroTik Captive Portal  │ (Redirect)
└────────┬─────────────────┘
         │
         │ Redirects to Flask App
         ▼
┌──────────────────────────┐
│   FLASK WEB SERVER       │ (Port 5000/80)
│   - Customer Portal      │
│   - Admin Dashboard      │
│   - Payment Processing   │
└────────┬─────────────────┘
         │
         │ Payment Flow
         ▼
┌──────────────────────────┐
│   PAYSTACK API           │
│   - Card Payment         │
│   - Mobile Money         │
│   - Bank Transfer        │
└────────┬─────────────────┘
         │
         │ Webhook Callback
         ▼
┌──────────────────────────┐
│  FLASK WEBHOOK HANDLER   │
│  - Verify Payment        │
│  - Create Hotspot User   │
│  - Grant Internet Access │
└──────────────────────────┘
         │
         │ API Call
         ▼
┌──────────────────────────┐
│  MIKROTIK API            │
│  - Add User to Hotspot   │
│  - Set Speed Limit       │
│  - Set Time Limit        │
└──────────────────────────┘
         │
         │ Grants Access
         ▼
┌──────────────────────────┐
│  USER GETS INTERNET      │ ✅
└──────────────────────────┘
```

---

## 🔐 Security Architecture

### 1. **Paystack Webhook Security**
- HMAC-SHA512 signature verification
- Validates webhook authenticity
- Prevents fraudulent payment notifications

### 2. **Admin Authentication**
- Flask-Login session management
- Password hashing with Werkzeug
- Role-based access control (admin, super_admin)

### 3. **MikroTik API Security**
- Dedicated API user account (non-admin)
- IP-restricted API access
- Encrypted connection (if using API-SSL)

### 4. **Environment Variables**
- Sensitive credentials in `.env` file
- Never committed to version control
- Production uses server environment variables

---

## 📊 Database Schema

```
┌─────────────────────────────────────────────────────────────┐
│ Admin Table                                                 │
├─────────────────────────────────────────────────────────────┤
│ id (PK) | username | email | password_hash | role | created_at│
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│ Package Table                                               │
├─────────────────────────────────────────────────────────────┤
│ id (PK) | name | slug | price | duration_hours |            │
│ data_limit_mb | speed_limit | description | is_active |     │
│ sort_order | created_at                                      │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│ User Table                                                  │
├─────────────────────────────────────────────────────────────┤
│ id (PK) | mac_address (UNIQUE) | email | phone | username | │
│ password | package_id (FK) | expires_at | payment_reference │
│ amount | total_purchases | status | created_at              │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│ Transaction Table                                           │
├─────────────────────────────────────────────────────────────┤
│ id (PK) | reference (UNIQUE) | email | phone | amount |     │
│ status | package_id (FK) | mac_address | payment_method |   │
│ created_at | completed_at                                    │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│ SystemSettings Table                                        │
├─────────────────────────────────────────────────────────────┤
│ id (PK) | key (UNIQUE) | value | updated_at                 │
└─────────────────────────────────────────────────────────────┘
```

---

## 🚀 Technology Stack

### Backend
- **Python 3.8+**: Core programming language
- **Flask 3.0**: Web framework
- **Flask-SQLAlchemy**: ORM for database
- **Flask-Login**: User session management
- **librouteros**: MikroTik RouterOS API client
- **APScheduler**: Background task scheduling

### Frontend
- **Bootstrap 5**: UI framework
- **JavaScript (Vanilla)**: Client-side logic
- **Jinja2**: Template engine

### Payment Gateway
- **Paystack**: Payment processing (GHS currency)
- **Webhook**: Real-time payment verification

### Infrastructure
- **MikroTik RouterOS**: Hotspot management
- **Starlink**: Internet source
- **SQLite**: Database (development)
- **PostgreSQL/MySQL**: Database (production - recommended)
- **Nginx**: Reverse proxy
- **Gunicorn**: WSGI server
- **Ubuntu Server**: Hosting OS

---

## 📡 System Flow Sequence

### User Connection Flow
```
1. User connects to WiFi network
   └─> DHCP assigns IP (192.168.88.x)

2. User tries to browse internet
   └─> MikroTik intercepts request
   └─> Redirects to captive portal

3. Flask app receives request with MAC address
   └─> Checks if MAC has active session
   └─> If YES: Show active page
   └─> If NO: Show package selection page

4. User selects package and clicks "Pay Now"
   └─> Flask creates transaction in database
   └─> Calls Paystack API to initialize payment
   └─> Returns payment URL

5. User redirected to Paystack payment page
   └─> Enters card/mobile money details
   └─> Completes payment

6. Paystack sends webhook to Flask
   └─> Flask verifies webhook signature
   └─> Confirms payment status
   └─> Creates hotspot user credentials
   └─> Calls MikroTik API to add user
   └─> Grants internet access

7. User redirected to success page
   └─> Shows credentials and expiry time
   └─> Internet access active
```

### Background Expiry Flow
```
1. APScheduler runs every 5 minutes
   └─> Queries database for expired sessions

2. For each expired session:
   └─> Calls MikroTik API to remove user
   └─> Updates user status to "expired"
   └─> Logs activity

3. Next time user tries to browse:
   └─> Redirected back to payment page
```

---

## ⚖️ Scalability Considerations

### Current Capacity
- **Users**: 100-500 concurrent users
- **Transactions**: ~10,000/month
- **Database**: SQLite suitable for small deployments

### Scaling Options

#### 1. **Horizontal Scaling**
- Deploy multiple Flask instances behind load balancer
- Use Redis for session storage
- Centralize database (PostgreSQL/MySQL)

#### 2. **Database Optimization**
- Migrate to PostgreSQL
- Add database indexes on frequently queried fields
- Implement connection pooling

#### 3. **Caching**
- Redis cache for package data
- Cache active user sessions
- CDN for static assets

#### 4. **Message Queue**
- RabbitMQ/Celery for background tasks
- Async payment processing
- Email/SMS notifications

### High Availability
```
┌────────────┐
│ Load       │
│ Balancer   │ (Nginx/HAProxy)
└─────┬──────┘
      │
  ┌───┴───┬────────┬────────┐
  │       │        │        │
┌─▼─┐   ┌─▼─┐   ┌─▼─┐   ┌─▼─┐
│App│   │App│   │App│   │App│ (Flask instances)
└─┬─┘   └─┬─┘   └─┬─┘   └─┬─┘
  │       │        │        │
  └───┬───┴────────┴────────┘
      │
  ┌───▼─────┐
  │PostgreSQL│ (Primary)
  └───┬─────┘
      │
  ┌───▼─────┐
  │PostgreSQL│ (Replica)
  └─────────┘
```

---

## 🔒 Security Best Practices

1. **Environment Variables**: Never hardcode credentials
2. **HTTPS Only**: Use SSL/TLS in production (Let's Encrypt)
3. **Webhook Verification**: Always verify Paystack signatures
4. **SQL Injection**: Use SQLAlchemy parameterized queries
5. **XSS Protection**: Jinja2 auto-escapes templates
6. **CSRF Protection**: Implement Flask-WTF for forms
7. **Rate Limiting**: Use Flask-Limiter to prevent abuse
8. **Firewall**: Restrict MikroTik API access to Flask server IP
9. **Backup**: Daily database backups
10. **Monitoring**: Log all transactions and errors

---

## 📈 Performance Optimization

### Response Times (Target)
- Package selection page: < 200ms
- Payment initialization: < 500ms
- MikroTik user creation: < 1s
- Webhook processing: < 2s

### Database Optimization
```sql
-- Add indexes for performance
CREATE INDEX idx_user_mac ON user(mac_address);
CREATE INDEX idx_user_expires ON user(expires_at);
CREATE INDEX idx_transaction_ref ON transaction(reference);
CREATE INDEX idx_transaction_status ON transaction(status);
CREATE INDEX idx_transaction_completed ON transaction(completed_at);
```

### Caching Strategy
- Package list: Cache for 5 minutes
- Active user check: Cache for 30 seconds
- Dashboard stats: Cache for 1 minute

---

## 🧪 Testing Strategy

### Unit Tests
- Database models
- Payment verification logic
- MikroTik API functions

### Integration Tests
- End-to-end payment flow
- Webhook handling
- User creation and expiry

### Load Tests
- Concurrent payment processing
- MikroTik API rate limits
- Database query performance

---

## 📱 Mobile Responsiveness

All customer-facing pages are fully responsive:
- Bootstrap 5 grid system
- Mobile-first design
- Touch-friendly buttons
- Optimized for 3G/4G networks

---

## 🔧 Maintenance & Monitoring

### Daily Tasks
- Check error logs
- Verify Paystack reconciliation
- Monitor active users

### Weekly Tasks
- Database backup verification
- Review failed transactions
- Update package pricing if needed

### Monthly Tasks
- Security updates
- Performance analysis
- Revenue reports

### Monitoring Tools
- Uptime monitoring (UptimeRobot)
- Error tracking (Sentry)
- Analytics (Google Analytics)
- Server monitoring (Netdata)

---

## 🆘 Disaster Recovery

### Backup Strategy
- **Database**: Daily automated backups
- **Configuration**: Git repository
- **MikroTik**: Regular configuration exports

### Recovery Time Objectives
- **Database restore**: 15 minutes
- **Application redeployment**: 30 minutes
- **Full system recovery**: 2 hours

---

## 📞 Support & Maintenance

### Customer Support
- Email: support@yourcompany.com
- Phone: +233 XXX XXX XXX
- WhatsApp: Integration available

### Admin Tools
- Dashboard for monitoring
- Manual user creation
- Transaction management
- Package configuration

---

## 🎯 Future Enhancements

1. **Mobile App**: Native Android/iOS apps
2. **Social Auth**: Login with Google/Facebook
3. **Loyalty Program**: Rewards for frequent users
4. **Multiple Routers**: Support for multiple locations
5. **Analytics Dashboard**: Advanced reporting
6. **API Access**: Third-party integrations
7. **SMS Notifications**: Purchase confirmations
8. **WhatsApp Bot**: Customer support automation
