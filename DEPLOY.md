# ติดตั้งขึ้นเครื่อง / Cloud

ระบบเป็นโปรแกรม Python ตัวเดียว (FastAPI) ต้องการ Python 3.11 ขึ้นไป (ทดสอบกับ 3.13) และรันค้างตลอดเวลา
**โฮสติ้งแบบ PHP/cPanel ธรรมดารันไม่ได้** ต้องเป็นเครื่องที่รัน Python ได้ (VPS, เครื่องเซิร์ฟเวอร์, Docker, หรือบริการอย่าง Render)

> สถานะการทดสอบ: `run.sh` ทดสอบจริงบน Linux แล้ว ส่วน `run.bat`, Docker และ Render **ยังไม่เคยทดสอบรันจริง** (เขียนตามแบบมาตรฐาน) ลองบนเครื่องปลายทางก่อนวันใช้งาน

## ทางที่ 1: คำสั่งเดียว (แนะนำ ใช้ได้กับ Linux / วินโดวส์)

```bash
git clone https://github.com/TOBEDIEX/auto-timetable.git
cd auto-timetable
git checkout claude/initial-import
./run.sh          # วินโดวส์: run.bat
```

ครั้งแรกสคริปต์จะ ติดตั้งแพ็กเกจ, **สร้างรหัสผ่านและ secret แบบสุ่ม** ลงไฟล์ `.env` (พิมพ์รหัสให้ดูครั้งเดียว) แล้วเปิดเซิร์ฟเวอร์ที่พอร์ต 8000
ครั้งต่อไปรันคำสั่งเดิม ใช้ `.env` เดิม ถ้าลืมรหัส เปิดไฟล์ `.env` ดู

- สคริปต์ตั้ง `TT_REQUIRE_SECURE=1`: ถ้ามีใครลบรหัสออกจนกลับไปใช้ค่าเริ่มต้น ระบบ**ไม่ยอมเริ่ม** (กันเปิดให้คนอื่นเข้าด้วยรหัสที่เดาได้)
- ใช้ LLM ผู้ช่วย: เพิ่มบรรทัดใน `.env`
  ```
  TT_LLM_BASE_URL=https://api.groq.com/openai/v1
  TT_LLM_API_KEY=...
  TT_LLM_MODEL=openai/gpt-oss-120b
  ```
- รับไฟล์ `.rar` / `.7z` ต้องมีไลบรารี libarchive บนเครื่อง (Linux: `apt install libarchive13`) ถ้าไม่มี ระบบรับ `.zip` ได้ตามปกติและแจ้งผู้ใช้เอง

### ให้รันค้างหลังปิดหน้าต่าง
- **Linux:** ใช้ `tmux` หรือ systemd (ตัวอย่าง `/etc/systemd/system/timetable.service`)
  ```ini
  [Service]
  WorkingDirectory=/srv/auto-timetable
  ExecStart=/srv/auto-timetable/run.sh
  Restart=always
  User=timetable
  [Install]
  WantedBy=multi-user.target
  ```
- **วินโดวส์:** เปิด `run.bat` ทิ้งไว้ หรือสร้างงานใน Task Scheduler ให้รันตอนเปิดเครื่อง

## ทางที่ 2: Docker
```bash
cp .env.example .env   # หรือสร้างไฟล์ .env เองตามด้านล่าง
docker compose up -d --build
```
ไฟล์ `.env` ข้าง `docker-compose.yml` ต้องมี `TT_SECRET`, `TT_ADMIN_PASSWORD`, `TT_TEACHER_PASSWORD`, `TT_STUDENT_PASSWORD` (สร้างค่าสุ่มได้ด้วย `python -m app.makeenv`) ถ้าขาด compose จะหยุดพร้อมบอกว่าขาดตัวไหน ข้อมูลตารางเก็บใน volume `ttdata` ไม่หายเวลาสร้าง container ใหม่

## ทางที่ 3: Render
`render.yaml` เตรียมไว้แล้ว ผูก repo แล้วใส่ค่า environment ตามชื่อใน `render.yaml` (รหัสผ่าน, `TT_SECRET`) ต้องใส่ `TT_REQUIRE_SECURE=1` ด้วย

## เปิดให้คนอื่นเข้า
- เปิดพอร์ต 8000 ในไฟร์วอลล์ (หรือวาง nginx หน้าระบบแล้วใช้ HTTPS) แล้วเข้าที่ `http://ไอพีเครื่อง:8000`
- ใช้งานผ่านมือถือได้ (หน้าเว็บปรับตามจอ)
- บัญชี: `admin` (ผู้ดูแล), `teacher` (ครู ดูอย่างเดียว), `student` (นักเรียน ดูอย่างเดียว)

## อัปเดตโค้ด
```bash
git pull origin claude/initial-import
# แล้วรีสตาร์ต run.sh (Ctrl+C แล้วรันใหม่) หรือ docker compose up -d --build
```
ข้อมูลที่จัดไว้อยู่ในโฟลเดอร์ `data/` (ไม่อยู่ใน git) ไม่หายตอน pull

## ตรวจว่าระบบทำงาน
- `GET /healthz` ต้องตอบ `{"ok": true}`
- ล็อกอินเป็น admin ต้อง**ไม่เห็นแถบแดง** "ระบบยังใช้ค่าเริ่มต้น..." (ถ้าเห็น แปลว่ายังใช้รหัสผ่านเริ่มต้น)
- โยนข้อมูลตัวอย่าง (ปุ่ม เล็ก/กลาง/ใหญ่ ที่หน้าแรก) ต้องจัดตารางเสร็จ

## ปัญหาที่พบบ่อย
| อาการ | สาเหตุ / วิธีแก้ |
|---|---|
| เปิดจากเครื่องอื่นไม่ได้ | ไฟร์วอลล์ปิดพอร์ต 8000 หรือรันแบบ `--host 127.0.0.1` (สคริปต์ใช้ `0.0.0.0` แล้ว) |
| ไม่เริ่ม: "ยังใช้ค่าเริ่มต้นของ ..." | ตั้งรหัสผ่านใน `.env` ให้เป็นค่าใหม่ (ลบ `.env` แล้วรันใหม่เพื่อสร้างใหม่) |
| `.rar` อัปแล้วขึ้น "เซิร์ฟเวอร์นี้ยังไม่รองรับ" | ไม่มี libarchive บนเครื่อง ให้บีบเป็น `.zip` แทน |
| จัดตารางข้อมูลใหญ่ช้า | ตัวแก้ปัญหาใช้ CPU หนัก ใช้เครื่องหลาย core และเลือกความละเอียด "เร็ว" ตอนทดลอง |
| รีสตาร์ตแล้วตารางหาย | ตรวจว่าโฟลเดอร์ `data/` (หรือ volume) ไม่ถูกลบ |


## ลองใน GitHub Codespaces (ทำ demo ให้คนอื่นดู)
1. ที่ repo กด **Code → Codespaces → Create codespace** (มี `.devcontainer` ติดตั้ง Python 3.13, libarchive และ requirements ให้เอง รอให้เสร็จ)
2. ใน terminal รัน `./run.sh` ครั้งแรกจะสร้างรหัสผ่านสุ่มของ `admin`, `teacher`, `student` แล้วพิมพ์ให้ **ครั้งเดียว** (เก็บอยู่ในไฟล์ `.env` ที่ไม่ขึ้น git) จดไว้
3. แท็บ **Ports** จะมีพอร์ต 8000 กดไอคอนเปิดในเบราว์เซอร์
4. จะให้คนอื่นเปิดดูได้ ต้องคลิกขวาที่พอร์ต 8000 → **Port Visibility → Public** (ค่าเริ่มต้นเป็น Private เปิดได้เฉพาะคนที่ล็อกอิน GitHub บัญชีเดียวกัน) แล้วส่งลิงก์พร้อมรหัสผ่านของ `teacher` (ดูอย่างเดียว) หรือ `admin` (ทำได้ทุกอย่าง) กลับไปตั้ง Private หลังดูเสร็จ
5. ผู้ช่วย AI แบบ LLM (ไม่จำเป็น เพราะมีแบบอ่านภาษาไทยในตัว): ตั้ง Codespaces secret ชื่อ `TT_LLM_BASE_URL`, `TT_LLM_API_KEY`, `TT_LLM_MODEL` ที่ Settings → Codespaces → Secrets แล้วรีสตาร์ต codespace **ห้ามใส่ key ลงไฟล์ในโปรเจกต์**
6. Codespace หยุดเองเมื่อไม่ได้ใช้งาน ข้อมูลในโฟลเดอร์ `data/` ยังอยู่ แต่เซิร์ฟเวอร์ต้องกด `./run.sh` ใหม่
