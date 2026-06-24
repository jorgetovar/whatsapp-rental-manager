# Phase 4 — Admin Fee Payment Links (🔜 Next)

El arrendador guarda, por inmueble, el valor de la administración y el link de pago (ej.
avalpaycenter). El bot se lo devuelve cuando lo pide. **No procesa pagos** — solo almacena el dato
y entrega el link para que el arrendador pague por fuera.

---

## Problema

Los arrendadores pagan la administración de cada inmueble por portales externos y hoy guardan los
montos y links sueltos en sus notas:

```
- $286.300 — Administración Ikea 2404 — https://avalpaycenter.com/... — pagó hasta 05/06
- $241.200 — Administración PH 5702  — https://avalpaycenter.com/... — pagó hasta 05/06
```

Quieren que el bot, que ya conoce sus inmuebles, centralice esto.

---

## Alcance

- Guardar/actualizar por inmueble: valor de administración + link de pago + (opcional) "pagado hasta".
- Consultar: `list_properties` muestra administración y link junto a cada inmueble.
- **Fuera de alcance:** procesar pagos, pasarela, recordatorios automáticos de administración,
  pagos genéricos no ligados a inmuebles.

---

## Data model

`Property` ya tiene `adminFee` (int). Se agregan dos campos opcionales:

| Campo | Tipo | Notas |
|-------|------|-------|
| `adminPaymentUrl` | str (default `""`) | Link del portal de pago |
| `adminPaidThrough` | str (default `""`) | Fecha hasta la que está pagada, `YYYY-MM-DD` |

Sin tablas nuevas. Solo atributos DynamoDB en los ítems `Property` existentes.

---

## Tools

### `set_admin_payment(property_alias, admin_fee=0, payment_url="", paid_through="")`

Guarda o actualiza administración, link y/o fecha pagada de un inmueble. Los campos con valor
vacío/cero no sobreescriben lo que ya existe. Valida que el inmueble exista por alias (patrón de
`update_canon` en `agent/tools/landlord.py`). Solo rol `landlord`.

Ejemplo de respuesta:
> ✅ Administración de *Ikea 2404* actualizada: $286.300 — pagado hasta 2025-06-05.

### `list_properties` — extendida

Cuando un inmueble tiene `adminPaymentUrl` o `adminFee > 0`, agregar una línea de detalle justo
debajo:

```
🟢 *Ikea 2404* — Canon: $1.500.000 — Inquilino: Juan (día 5, inicio 2024-03-01)
   💳 Adm: $286.300 · https://www.avalpaycenter.com/... · Pagado hasta: 2025-06-05
```

Solo se muestran los campos que existan (sin link → no se imprime esa parte;
sin `adminPaidThrough` → no se imprime la fecha).

---

## Seguridad / privacidad

- `set_admin_payment` requiere `role == landlord`, scope por `landlordId`.
- El link y la fecha de pago pertenecen al arrendador — no se exponen a inquilinos.

---

## Out of scope

- Procesamiento de pagos / conciliación / comisiones.
- Recordatorios automáticos de vencimiento de administración.
- Pagos no asociados a un inmueble registrado.
