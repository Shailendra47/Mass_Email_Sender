# Profilent - Mass Email Sender & Dashboard Mailmerge

A full-stack, enterprise-grade mass email dispatcher designed according to your exact specifications, handwritten paper diagram, and advanced workflow requirements.

---

## 🚀 Quick Start

### Option 1: Standard Local Launch
Run in terminal:
```bash
python app.py
```
Then open your browser at:
👉 **[http://localhost:5000](http://localhost:5000)**

### Option 2: Launch with Public NGROK Tunnel
Run in terminal:
```bash
python app.py --ngrok
```
This automatically starts an ngrok tunnel and outputs your public URL (e.g. `https://xxxx.ngrok-free.app`), allowing you to access the web console from anywhere (mobile, remote team, external network)!

---

## 🔑 Login Credentials (Admin)
As specified in your paper diagram:
- **Username:** `Admin`
- **Password:** `PPL123`

---

## 🌐 Ngrok Functionality

The application includes built-in Ngrok integration:
1. **Top Bar Status Pill**: Real-time indicator (`Ngrok: Online` or `Ngrok: Offline`). Click to open tunnel controls.
2. **Public URL Sharing**: 1-click **Copy URL** and **Open in Browser** buttons.
3. **In-App Controls**:
   - Start or Stop the tunnel with 1 click without restarting the server.
   - Configure your Ngrok Authtoken (saved securely locally).
   - Set an optional Custom Domain (for paid ngrok plans).
   - Option to toggle **"Automatically start Ngrok on server boot"**.
4. **Command Line & Batch Launchers**:
   - `run_with_ngrok.bat`: 1-click launcher for Windows with tunnel.
   - `python app.py --port 8080 --ngrok`: CLI flag.
   - `python app.py --token YOUR_AUTHTOKEN`: Set token via command line.

---

## ⚡ Advanced Features Implemented

### 1. ⚙️ Manual Daily Sending Limit Per Email
- Each sender email has an independently editable daily limit (e.g., 50, 100, 200 emails/day).
- In the **Sender IDs** tab, click **"Edit Limit"** or use the inline number input to adjust the limit at any time.
- The system automatically enforces the daily quota using a round-robin rotation across active senders and prevents exceeding limits.

### 2. ⏱️ Configurable Gap Between Emails (e.g., 2 Minutes)
- In the Compose window, configure the exact gap between consecutive email transmissions:
  - Supports both **Seconds** and **Minutes** units (e.g. `2 minutes`, `30 seconds`, `5 minutes`).
  - Quick presets provided: **15s**, **1m**, **2m**, **5m**.
- Live throttle countdown during sending displays current progress and remaining wait seconds before the next email is fired.

### 3. 🌍 Scheduled Dispatch with Full Timezone Support
- Choose between **"Send Now"** or **"Schedule with Timezone"**.
- Set the exact target date and time using an intuitive picker.
- Complete timezone support covering **550+ IANA timezones** grouped into popular regions:
  - US Eastern (`America/New_York`), US Pacific (`America/Los_Angeles`), US Central (`America/Chicago`)
  - India Standard Time (`Asia/Kolkata` - IST)
  - GMT / British Summer Time (`Europe/London`)
  - Central European Time (`Europe/Berlin`, `Europe/Paris`)
  - Singapore / China Standard Time (`Asia/Singapore`, `Asia/Shanghai`)
  - UTC and worldwide timezones.
- The background daemon scheduler checks every 10 seconds and automatically fires dispatches when the target timestamp in the selected timezone is reached.
- Manage upcoming jobs in the **Scheduled Queue** on the Dashboard with one-click cancellation.

### 4. 📁 CSV Upload with Interactive Field Mapping
- Upload any external CSV file in the **Contacts** tab via the **"Upload CSV & Map Fields"** button.
- Handles various file encodings automatically (`UTF-8`, `UTF-8-BOM`, `CP1252`, `Latin-1`).
- Interactive mapping table allows matching any custom CSV column to tool fields:
  - CSV Column (e.g. `Email Address`, `Work Email`) ➡️ **`email`** (Required)
  - CSV Column (e.g. `Client First Name`, `Given Name`) ➡️ **`First_Name`**
  - CSV Column (e.g. `Client Last Name`, `Surname`) ➡️ **`Last_Name`**
  - CSV Column (e.g. `Business / Org`, `Company`) ➡️ **`Company_Name`**
  - CSV Column (e.g. `Role`, `Designation`) ➡️ **`Job_Title`**
  - CSV Column (e.g. `Web URL`, `Site`) ➡️ **`Website`**
- Real-time **Sample Preview** shows how the first 3 mapped contacts will look before saving.

### 5. 👥 Contact Groups (e.g., Group 1, Group 2)
- Save imported contacts into named groups (e.g. `Group 1 - Commercial Cleaners`, `Group 2 - Real Estate Leads`).
- In the **Compose** screen, select **"Contact Group"** from the 3-way audience selector.
- Pick any group from the dropdown; the system displays total contacts and the date the group was last emailed.
- Dynamic merge tags (`{first_name}`, `{company_name}`, etc.) are automatically personalized for each contact in the selected group.

### 6. 📊 Dashboard Tracking & Follow-up Emails
- **Sent Date Tracking**: The Dashboard Sessions table and Contact Groups cards display the exact date and time each group was emailed.
- **Follow-up Trigger**: Click the **"Follow-Up"** button on any completed session row in the Dashboard:
  - Opens the dedicated **Follow-up Modal**.
  - Audience filtering: Choose between **"Only successfully sent recipients"** or **"All recipients"**.
  - Personalize subject and follow-up pitch with prefilled merge tags.
  - Set a custom gap between follow-up emails and optionally schedule it for a future date/timezone.
  - Follow-up sessions are clearly tagged with a blue `Follow-up` badge and link back to the parent session.

---

## 📋 Core Diagram Workflow (Handwritten Paper)

### 1. 🔐 Admin Authentication
- Username: `Admin` / Password: `PPL123`.

### 2. 👥 Sender (From) IDs Management
- Add, Remove, View Quotas, Update, and Test SMTP Connections.

### 3. ✉️ Mail Draft (Outlook Design)
- Microsoft Outlook styled toolbar, rich text formatting, merge tags, and live preview modal.

### 4. 🎯 Receiver (To) Options
- **Single Recipient**: One-off emails with custom tag attributes.
- **Multiple Recipients (10 - 50)**: Manual comma/line separated lists with quick 10/25/50 presets.
- **Contact Groups**: Select any saved group imported via CSV.

### 5. 🔀 Two Dispatch Paths
- **Path A: Direct Sent**: Sends immediately to all recipients and logs as a Group Session in Dashboard Mailmerge.
- **Path B: Email Validator**: Deep RFC syntax check, disposable domain detection, and live DNS MX resolution:
  - Separates contacts into **Valid** and **Invalid** lists.
  - **Download CSV**: Export validated or invalid records.
  - **Sent Validated Mail**: Dispatch exclusively to valid addresses and record session in Dashboard Mailmerge.

### 6. 📊 Dashboard Mailmerge
- Real-time metrics: Total Sessions, Total Sent, Delivery Success Rate %, and Daily Quota.
- Scheduled Queue with cancellation controls.
- Comprehensive session audit logs and CSV export.
