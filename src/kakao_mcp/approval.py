"""Local consent UI. No MCP approval token, affirmative default or stored grant."""
import threading

APPROVAL_TIMEOUT_SECONDS = 120


def confirm_send(room_name: str, message: str, cancelled: threading.Event, *, replace_prompt: bool = False) -> bool:
    # Import lazily: headless/no-Tk systems may read, but cannot approve sends.
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    approved = False
    try:
        root.title("카카오톡 MCP · 이번 메시지 전송 승인")
        root.geometry("700x620")
        root.minsize(600, 500)
        root.attributes("-topmost", True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)
        ttk.Label(root, text="아래 방과 원문을 직접 확인하세요. 승인하면 이번 1건만 전송을 시도합니다.",
                  wraplength=650).grid(row=0, column=0, padx=20, pady=12, sticky="w")
        ttk.Label(root, text="받는 방: " + room_name, wraplength=650).grid(
            row=1, column=0, padx=20, pady=8, sticky="w")
        ttk.Label(root, text="전송할 원문 (스크롤하여 전체 확인)").grid(
            row=2, column=0, padx=20, sticky="w")
        body = ttk.Frame(root)
        body.grid(row=3, column=0, padx=20, pady=8, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        text = tk.Text(body, wrap="word", height=16)
        scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.insert("1.0", message)
        text.configure(state="disabled")
        text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        checked = tk.BooleanVar(root, value=False)

        def cancel():
            root.quit()

        def approve():
            nonlocal approved
            if checked.get() and not cancelled.is_set():
                approved = True
            root.quit()

        consent = "방과 메시지 원문 전체를 확인했습니다."
        if replace_prompt:
            consent += " 입력창의 ‘메시지 입력’ 문구를 교체하는 데 동의합니다."
        ttk.Checkbutton(root, variable=checked, text=consent).grid(
            row=4, column=0, padx=20, pady=8, sticky="w")
        buttons = ttk.Frame(root)
        buttons.grid(row=5, column=0, padx=20, pady=12, sticky="e")
        cancel_button = ttk.Button(buttons, text="취소", command=cancel)
        cancel_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="이번 1건 전송 승인", command=approve).pack(side="left")
        cancel_button.focus_set()
        root.protocol("WM_DELETE_WINDOW", cancel)
        # Enter must never accidentally approve a prompt that just appeared.
        root.bind("<Return>", lambda _: cancel())
        root.bind("<Escape>", lambda _: cancel())
        root.after(APPROVAL_TIMEOUT_SECONDS * 1000, cancel)

        def check_cancelled():
            if cancelled.is_set():
                cancel()
            else:
                root.after(100, check_cancelled)

        root.after(100, check_cancelled)
        root.mainloop()
        return approved and not cancelled.is_set()
    finally:
        root.destroy()
