from fastapi import APIRouter, Request, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import User, Product
from app.dependencies import require_user, templates
from app.scheduler import is_checking, start_check
from app.tracking import InvalidUrl, LimitReached, MAX_PRODUCTS, add_product as track_product, failing_products

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product)
        .where(Product.user_id == user.id, Product.is_active == True)  # noqa: E712
        .options(selectinload(Product.price_history))
        .order_by(Product.created_at.desc())
    )
    products = result.scalars().all()

    failing = await failing_products(db, user.id)

    products_data = []
    for p in products:
        history = sorted(p.price_history, key=lambda h: h.recorded_at)
        prev_price = float(history[-2].price) if len(history) >= 2 else None
        curr_price = float(p.current_price) if p.current_price else None
        change = None
        if prev_price and curr_price:
            change = ((curr_price - prev_price) / prev_price) * 100
        prices = [float(h.price) for h in history]
        lowest = min(prices, default=None)
        products_data.append({
            "product": p,
            "prev_price": prev_price,
            "change": change,
            "lowest": lowest,
            # Con un precio que nunca ha cambiado, «está en su mínimo» no dice nada
            "at_lowest": curr_price is not None and lowest != max(prices, default=None) and curr_price == lowest,
            "failure": failing.get(p.id),
            "checking": is_checking(p.id),
        })

    return templates.TemplateResponse(
        "dashboard.html",
        {"request": request, "user": user, "products_data": products_data,
         "checking_ids": [d["product"].id for d in products_data if d["checking"]],
         "failing": [d for d in products_data if d["failure"]]},
    )


@router.get("/product/add", response_class=HTMLResponse)
async def add_product_page(request: Request, user: User = Depends(require_user)):
    return templates.TemplateResponse("product_add.html", {"request": request, "user": user})


@router.post("/product/add")
async def add_product(
    request: Request,
    url: str = Form(...),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    error = None
    try:
        await track_product(db, user.id, url)
    except LimitReached:
        error = f"Has alcanzado el límite de {MAX_PRODUCTS} productos."
    except InvalidUrl:
        error = "Eso no parece un enlace. Debe empezar por https://"
    if error:
        return templates.TemplateResponse(
            "product_add.html",
            {
                "request": request,
                "user": user,
                "error": error,
            },
        )
    return RedirectResponse(url="/", status_code=302)


@router.get("/product/{product_id}", response_class=HTMLResponse)
async def product_detail(
    product_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product)
        .where(Product.id == product_id, Product.user_id == user.id)
        .options(selectinload(Product.price_history), selectinload(Product.check_failures))
    )
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404)

    history = sorted(product.price_history, key=lambda h: h.recorded_at)
    # Histórico mezclado: precios correctos y chequeos fallidos, del más reciente al más antiguo
    events = [{"at": h.recorded_at, "price": float(h.price), "error": None} for h in history]
    events += [{"at": f.recorded_at, "price": None, "error": f.reason} for f in product.check_failures]
    events.sort(key=lambda e: e["at"], reverse=True)
    lowest = min(history, key=lambda h: h.price, default=None)
    chart_labels = [h.recorded_at.strftime("%d/%m %H:%M") for h in history]
    chart_prices = [float(h.price) for h in history]

    return templates.TemplateResponse(
        "product_detail.html",
        {
            "request": request,
            "user": user,
            "product": product,
            "chart_labels": chart_labels,
            "chart_prices": chart_prices,
            "events": events,
            "lowest": lowest,
            "failure": (await failing_products(db, user.id)).get(product.id),
            "checking": is_checking(product.id),
            "checking_ids": [product.id],
        },
    )


@router.post("/product/{product_id}/check")
async def check_now(
    product_id: int,
    back: str = Form("detail"),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """Comprueba el precio en segundo plano; la página se recarga sola al terminar."""
    product = await db.get(Product, product_id)
    if not product or product.user_id != user.id:
        raise HTTPException(status_code=404)
    start_check(product.id, product.url)
    return RedirectResponse(url="/" if back == "list" else f"/product/{product_id}", status_code=302)


@router.get("/checking")
async def checking(user: User = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Ids de los productos del usuario que se están comprobando ahora."""
    ids = (await db.execute(select(Product.id).where(Product.user_id == user.id))).scalars()
    return {"ids": [i for i in ids if is_checking(i)]}


@router.post("/product/{product_id}/alerts")
async def update_alerts(
    product_id: int,
    request: Request,
    notify_on_drop: bool = Form(False),
    target_price: str = Form(""),
    target_percentage: str = Form(""),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product).where(Product.id == product_id, Product.user_id == user.id)
    )
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404)

    product.notify_on_drop = notify_on_drop
    product.target_price = float(target_price.replace(",", ".")) if target_price.strip() else None
    product.target_percentage = (
        float(target_percentage.replace(",", ".")) if target_percentage.strip() else None
    )
    await db.commit()
    return RedirectResponse(url=f"/product/{product_id}", status_code=302)


@router.post("/product/{product_id}/delete")
async def delete_product(
    product_id: int,
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Product).where(Product.id == product_id, Product.user_id == user.id)
    )
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404)
    await db.delete(product)
    await db.commit()
    return RedirectResponse(url="/", status_code=302)
