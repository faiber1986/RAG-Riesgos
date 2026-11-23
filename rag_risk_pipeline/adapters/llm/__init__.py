"""Adaptadores de LLM, agnósticos del proveedor.

`prompt.py` es el prompt de extracción compartido (dato puro, sin SDK): lo usan
por igual el adaptador de Anthropic (Batch + `cache_control`) y el de protocolo
OpenAI (DeepSeek, OpenAI, Gemini, Groq). `factory.py` cablea el que diga
`LLM_PROVIDER`, de modo que el pipeline y la webapp no nombran ningún proveedor.
"""
