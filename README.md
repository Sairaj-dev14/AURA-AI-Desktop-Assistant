# AURA AI — Your Personal Desktop Assistant

AURA is a Python-based desktop AI assistant designed to make everyday computer interactions easier through voice commands, AI-powered conversations, screen vision, and desktop automation.

Powered by a locally running AI model through Ollama, AURA brings together voice interaction, visual understanding, and computer-control capabilities in one desktop application.

## ✨ Features

- **AI Conversations:** Interact with a locally hosted Qwen 2.5 model.
- **Voice Interaction:** Activate AURA using wake words and communicate through speech.
- **Adaptive Voice Detection:** Automatically detects speech and natural pauses.
- **Screen Vision:** Capture and analyse screen content using a vision-language model.
- **Desktop Automation:** Perform supported computer tasks through integrated tools.
- **System Information:** Retrieve useful system and battery information.
- **Web Search:** Search the web through voice or text commands.
- **Text-to-Speech:** Receive spoken responses from AURA.
- **Custom Desktop Interface:** A dedicated Tkinter-based interface.

## 🧠 AI Architecture

AURA uses Ollama to connect with locally hosted AI models.

| Component | Technology |
|---|---|
| AI model | Qwen 2.5 7B |
| Vision model | Qwen 2.5 VL 3B |
| AI interface | OpenAI-compatible API |
| Voice recognition | SpeechRecognition |
| Speech output | pyttsx3 |
| Desktop interface | Tkinter |
| Computer automation | PyAutoGUI |
| Programming language | Python |

**Privacy note:** AI inference runs locally through Ollama. Speech recognition currently uses Google's speech recognition service, so voice recordings may be sent to Google for transcription.

## 🛠️ Requirements

- Windows 10/11
- Python 3.10 or later
- Ollama
- Microphone
- Internet connection for Google speech recognition and web search

## 🚀 Installation

### 1. Clone the repository

```bash
git clone https://github.com/Sairaj-dev14/AURA-AI.git
cd AURA-AI
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Install Ollama

Download Ollama from its official website:

https://ollama.com/

### 4. Download the AI models

```bash
ollama pull qwen2.5:7b
ollama pull qwen2.5vl:3b
```

### 5. Start Ollama

Make sure Ollama is running locally.

### 6. Launch AURA

```bash
python AURA_BLACK_NEURAL_UI.py
```

## 📁 Project Structure

```text
AURA-AI/
│
├── AURA_BLACK_NEURAL_UI.py
├── computer_tools.py
├── requirements.txt
├── README.md
└── .gitignore
```

## 🔮 Future Improvements

- Improved multilingual voice recognition.
- More advanced screen understanding.
- Expanded desktop automation.
- Better conversational context management.
- Additional integrations and system tools.

## 👨‍💻 Developer

**Sairaj Savale**

Built as a personal AI desktop assistant project to explore Python, local AI models, voice processing, computer vision, and desktop automation.

---

*Building a smarter desktop experience, one feature at a time.*