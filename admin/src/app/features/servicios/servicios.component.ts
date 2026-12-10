import { Component, OnDestroy, OnInit, signal } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';

import { ConferenciaConfig, ConferenciaVipConfig, NumeroRelampagoConfig, RelampagoPersonalizadoConfig, RifaEnumeradaBoleta, RifaEnumeradaConfig, RifaEnumeradaLote, ServiciosAdminService, TablaNumerologicaConfig, VipConfig, VipMasivoLote } from '../../core/services/servicios-admin.service';

@Component({
  selector: 'app-servicios',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './servicios.component.html',
  styleUrl: './servicios.component.scss',
})
export class ServiciosComponent implements OnInit, OnDestroy {
  loading = signal(false);
  savingRe = signal(false);
  subiendoBaseRe = signal(false);
  cargandoExcelRe = signal(false);
  enviandoRe = signal(false);
  exportandoRe = signal(false);
  loteRe = signal<RifaEnumeradaLote | null>(null);
  incluirRepetidosRe = false;
  cantidadGuardadaRe = 1;
  celularRetiro = '';
  cantidadManual = 1;
  soloNoPagadasRe = false;
  accionRe = signal(false);
  private timerRetiro: ReturnType<typeof setTimeout> | null = null;
  buscandoRetiro = signal(false);
  retirando = signal(false);
  boletasRetiro = signal<RifaEnumeradaBoleta[] | null>(null);
  seleccionRetiro = signal<number[]>([]);
  reDesde = '';
  reHasta = '';
  private pollRe: ReturnType<typeof setInterval> | null = null;
  diasVipMasivo = 15;
  bienvenidaVipMasivo = true;
  savingVipMasivo = signal(false);
  cargandoVipMasivo = signal(false);
  procesandoVipMasivo = signal(false);
  exportandoVipMasivo = signal(false);
  terminandoVipGanadores = signal(false);
  loteVipMasivo = signal<VipMasivoLote | null>(null);
  private pollVipMasivo: ReturnType<typeof setInterval> | null = null;
  savingRelampago = signal(false);
  savingConferencia = signal(false);
  savingConferenciaVip = signal(false);
  savingVip = signal(false);
  savingRelampagoPers = signal(false);
  exportandoRifa = signal(false);
  savingTablaNum = signal(false);
  subiendoFotoTablaNum = signal(false);
  exportandoTablaNum = signal(false);
  tablaNumDesde = '';
  tablaNumHasta = '';
  rifaDesde = '';
  rifaHasta = '';
  ok = signal('');
  error = signal('');

  config: NumeroRelampagoConfig = {
    activo: false,
    valor: 0,
    numero: '',
  };

  conferencia: ConferenciaConfig = {
    activo: false,
    valor: 0,
    fecha_aviso: '',
    link_youtube: '',
  };

  conferenciaVip: ConferenciaVipConfig = {
    activo: false,
    valor: 0,
    fecha_aviso: '',
    link_youtube: '',
  };

  vip: VipConfig = {
    activo: false,
    valor: 0,
  };

  relampagoPers: RelampagoPersonalizadoConfig = {
    activo: false,
    valor: 0,
    vigencia_dias: 1,
    rifa_activo: false,
    rifa_descripcion: '',
  };

  tablaNum: TablaNumerologicaConfig = {
    activo: false,
    valor: 0,
    tiene_foto: false,
  };

  rifaEnum: RifaEnumeradaConfig = {
    activo: false,
    valor: 0,
    cantidad: 1,
    tiene_base: false,
    entrega_abierta: true,
  };

  constructor(private svc: ServiciosAdminService) {}

  ngOnInit(): void {
    this.cargar();
    this.cargarVipMasivo();
  }

  ngOnDestroy(): void {
    this.detenerPollRe();
    this.detenerPollVipMasivo();
    if (this.timerRetiro) clearTimeout(this.timerRetiro);
  }

  cargar() {
    this.cargarRifaEnum();
    this.loading.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.getNumeroRelampago().subscribe({
      next: (cfg) => {
        this.config = { ...cfg };
        this.svc.getConferencia().subscribe({
          next: (conf) => {
            this.conferencia = { ...conf };
            this.svc.getConferenciaVip().subscribe({
              next: (confVip) => {
                this.conferenciaVip = { ...confVip };
                this.svc.getVip().subscribe({
                  next: (vip) => {
                    this.vip = { ...vip };
                    this.svc.getRelampagoPersonalizado().subscribe({
                      next: (rp) => {
                        this.relampagoPers = { ...rp };
                        this.svc.getTablaNumerologica().subscribe({
                          next: (tn) => {
                            this.tablaNum = { ...tn };
                            this.loading.set(false);
                          },
                          error: () => {
                            this.loading.set(false);
                            this.error.set('No fue posible cargar la configuración de tabla numerológica.');
                          },
                        });
                      },
                      error: () => {
                        this.loading.set(false);
                        this.error.set('No fue posible cargar la configuración de número relámpago personalizado.');
                      },
                    });
                  },
                  error: () => {
                    this.loading.set(false);
                    this.error.set('No fue posible cargar la configuración de VIP.');
                  },
                });
              },
              error: () => {
                this.loading.set(false);
                this.error.set('No fue posible cargar la configuración de conferencia VIP.');
              },
            });
          },
          error: () => {
            this.loading.set(false);
            this.error.set('No fue posible cargar la configuración de conferencia.');
          },
        });
      },
      error: () => {
        this.loading.set(false);
        this.error.set('No fue posible cargar la configuración de servicios.');
      },
    });
  }

  cargarRifaEnum() {
    this.svc.getRifaEnumerada().subscribe({
      next: (cfg) => {
        this.rifaEnum = { ...cfg };
        this.cantidadGuardadaRe = cfg.cantidad;
      },
      error: () => this.error.set('No fue posible cargar la configuración de rifa enumerada.'),
    });
    this.svc.getUltimoLoteRifaEnumerada().subscribe({
      next: (lote) => this.setLoteRe(lote),
      error: () => this.setLoteRe(null),
    });
  }

  cargarVipMasivo() {
    this.svc.getVipMasivoConfig().subscribe({
      next: (cfg) => (this.diasVipMasivo = cfg.dias),
      error: () => this.error.set('No fue posible cargar los días por defecto de VIP masivo.'),
    });
    this.svc.getUltimoLoteVipMasivo().subscribe({
      next: (lote) => this.setLoteVipMasivo(lote),
      error: () => this.setLoteVipMasivo(null),
    });
  }

  private setLoteVipMasivo(lote: VipMasivoLote | null) {
    this.loteVipMasivo.set(lote);
    if (lote?.estado === 'procesando') this.iniciarPollVipMasivo();
    else this.detenerPollVipMasivo();
  }

  private iniciarPollVipMasivo() {
    if (this.pollVipMasivo) return;
    this.pollVipMasivo = setInterval(() => {
      const lote = this.loteVipMasivo();
      if (!lote) return this.detenerPollVipMasivo();
      this.svc.getLoteVipMasivo(lote.id).subscribe({ next: (actualizado) => this.setLoteVipMasivo(actualizado) });
    }, 3000);
  }

  private detenerPollVipMasivo() {
    if (this.pollVipMasivo) clearInterval(this.pollVipMasivo);
    this.pollVipMasivo = null;
  }

  guardarDiasVipMasivo() {
    const dias = Math.min(365, Math.max(1, Math.floor(Number(this.diasVipMasivo || 15))));
    this.savingVipMasivo.set(true);
    this.svc.updateVipMasivoConfig(dias).subscribe({
      next: (cfg) => {
        this.diasVipMasivo = cfg.dias;
        this.savingVipMasivo.set(false);
        this.ok.set('Días por defecto guardados.');
        this.error.set('');
      },
      error: (err) => {
        this.savingVipMasivo.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar los días.');
      },
    });
  }

  onExcelVipMasivo(event: Event) {
    const input = event.target as HTMLInputElement;
    const archivo = input.files?.[0];
    if (!archivo) return;
    if (!archivo.name.toLowerCase().endsWith('.xlsx')) {
      this.error.set('El archivo debe ser Excel .xlsx.');
      input.value = '';
      return;
    }
    const dias = Math.min(365, Math.max(1, Math.floor(Number(this.diasVipMasivo || 15))));
    this.cargandoVipMasivo.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.cargarExcelVipMasivo(archivo, dias, this.bienvenidaVipMasivo).subscribe({
      next: (lote) => {
        this.setLoteVipMasivo(lote);
        this.cargandoVipMasivo.set(false);
        input.value = '';
      },
      error: (err) => {
        this.cargandoVipMasivo.set(false);
        input.value = '';
        this.error.set(err?.error?.detail || 'No fue posible leer el Excel.');
      },
    });
  }

  procesarVipMasivo() {
    const lote = this.loteVipMasivo();
    if (!lote || lote.estado !== 'cargado') return;
    if (!confirm(`Se procesarán ${lote.validas} celulares. Los VIP con suscripción activa se omiten sin aviso; a los demás se les otorgarán ${lote.dias} días VIP y recibirán notificaciones. No se registran pagos. ¿Continuar?`)) return;
    this.procesandoVipMasivo.set(true);
    this.error.set('');
    this.svc.procesarLoteVipMasivo(lote.id).subscribe({
      next: (actualizado) => {
        this.setLoteVipMasivo(actualizado);
        this.procesandoVipMasivo.set(false);
      },
      error: (err) => {
        this.procesandoVipMasivo.set(false);
        this.error.set(err?.error?.detail || 'No fue posible iniciar el lote.');
      },
    });
  }

  terminarVipGanadoresMasivo() {
    this.error.set('');
    this.ok.set('');
    this.terminandoVipGanadores.set(true);
    this.svc.previewGanadoresVipMasivo().subscribe({
      next: ({ total }) => {
        if (total === 0) {
          this.terminandoVipGanadores.set(false);
          this.ok.set('No hay clientes de VIP masivo con VIP activo que ya hayan ganado.');
          return;
        }
        if (!confirm(`Se terminará el VIP de ${total} cliente(s) de VIP masivo que ya ganaron. Quedarán sin VIP y con la cuenta inhabilitada. ¿Continuar?`)) {
          this.terminandoVipGanadores.set(false);
          return;
        }
        this.svc.terminarVipGanadoresMasivo().subscribe({
          next: (res) => {
            this.terminandoVipGanadores.set(false);
            this.ok.set(`VIP terminado para ${res.total} cliente(s) de VIP masivo que ya ganaron.`);
          },
          error: () => {
            this.terminandoVipGanadores.set(false);
            this.error.set('No fue posible terminar el VIP de los ganadores.');
          },
        });
      },
      error: () => {
        this.terminandoVipGanadores.set(false);
        this.error.set('No fue posible consultar los ganadores de VIP masivo.');
      },
    });
  }

  descargarReporteVipMasivo() {
    this.exportandoVipMasivo.set(true);
    this.svc.exportarVipMasivo().subscribe({
      next: (blob: Blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'suscripciones_vip_masivas.xlsx';
        a.click();
        URL.revokeObjectURL(url);
        this.exportandoVipMasivo.set(false);
      },
      error: () => {
        this.exportandoVipMasivo.set(false);
        this.error.set('No fue posible descargar el informe VIP masivo.');
      },
    });
  }

  private setLoteRe(lote: RifaEnumeradaLote | null) {
    this.loteRe.set(lote);
    // Tras el aviso las solicitudes siguen llegando; se refresca hasta que todos pidan sus boletas.
    const esperandoSolicitudes = lote?.estado === 'finalizado' && lote.solicitaron < lote.avisos_enviados;
    if (lote?.estado === 'enviando' || esperandoSolicitudes) this.iniciarPollRe();
    else this.detenerPollRe();
  }

  private iniciarPollRe() {
    if (this.pollRe) return;
    this.pollRe = setInterval(() => {
      const lote = this.loteRe();
      if (!lote) {
        this.detenerPollRe();
        return;
      }
      this.svc.getLoteRifaEnumerada(lote.id).subscribe({ next: (l) => this.setLoteRe(l) });
    }, 5000);
  }

  private detenerPollRe() {
    if (this.pollRe) clearInterval(this.pollRe);
    this.pollRe = null;
  }

  celularesAEnviarRe(lote: RifaEnumeradaLote): number {
    return Math.max(0, lote.validas - (this.incluirRepetidosRe ? 0 : lote.ya_recibieron));
  }

  cambiarEntregaRe(abierta: boolean) {
    const anterior = this.rifaEnum.entrega_abierta;
    this.rifaEnum = { ...this.rifaEnum, entrega_abierta: abierta };
    this.error.set('');
    this.ok.set('');
    this.svc.updateEntregaRifaEnumerada(abierta).subscribe({
      next: (cfg) => {
        this.rifaEnum = { ...this.rifaEnum, entrega_abierta: cfg.entrega_abierta };
        this.ok.set(
          abierta
            ? 'Entrega de boletas reanudada.'
            : 'Entrega interrumpida: quienes pulsen SOLICITAR BOLETAS solo recibirán el aviso de ronda finalizada.',
        );
      },
      error: (err) => {
        this.rifaEnum = { ...this.rifaEnum, entrega_abierta: anterior };
        this.error.set(err?.error?.detail || 'No fue posible cambiar la entrega de boletas.');
      },
    });
  }

  guardarRifaEnum() {
    this.savingRe.set(true);
    this.error.set('');
    this.ok.set('');
    const payload = {
      activo: !!this.rifaEnum.activo,
      valor: Math.max(0, Number(this.rifaEnum.valor || 0)),
      cantidad: Math.min(100, Math.max(1, Number(this.rifaEnum.cantidad || 1))),
    };
    this.svc.updateRifaEnumerada(payload).subscribe({
      next: (cfg) => {
        this.rifaEnum = { ...cfg };
        this.cantidadGuardadaRe = cfg.cantidad;
        this.savingRe.set(false);
        this.ok.set('Configuración de Rifa enumerada guardada.');
      },
      error: (err) => {
        this.savingRe.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  onBaseRifaEnum(event: Event) {
    const input = event.target as HTMLInputElement;
    const archivo = input.files?.[0];
    if (!archivo) return;
    this.error.set('');
    this.ok.set('');
    if (archivo.type !== 'image/jpeg' && archivo.type !== 'image/png') {
      input.value = '';
      this.error.set('La imagen debe ser JPG o PNG.');
      return;
    }
    this.subiendoBaseRe.set(true);
    this.svc.subirBaseRifaEnumerada(archivo).subscribe({
      next: (cfg) => {
        this.rifaEnum = { ...this.rifaEnum, tiene_base: cfg.tiene_base };
        this.subiendoBaseRe.set(false);
        input.value = '';
        this.ok.set('Imagen base de Rifa enumerada guardada.');
      },
      error: (err) => {
        this.subiendoBaseRe.set(false);
        input.value = '';
        this.error.set(err?.error?.detail || 'No fue posible subir la imagen.');
      },
    });
  }

  onExcelRifaEnum(event: Event) {
    const input = event.target as HTMLInputElement;
    const archivo = input.files?.[0];
    if (!archivo) return;
    this.error.set('');
    this.ok.set('');
    if (!archivo.name.toLowerCase().endsWith('.xlsx')) {
      input.value = '';
      this.error.set('El archivo debe ser un Excel .xlsx.');
      return;
    }
    this.cargandoExcelRe.set(true);
    this.svc.cargarExcelRifaEnumerada(archivo).subscribe({
      next: (lote) => {
        this.setLoteRe(lote);
        this.cargandoExcelRe.set(false);
        input.value = '';
      },
      error: (err) => {
        this.cargandoExcelRe.set(false);
        input.value = '';
        this.error.set(err?.error?.detail || 'No fue posible leer el Excel.');
      },
    });
  }

  enviarRifaEnum() {
    const lote = this.loteRe();
    if (!lote) return;
    if (Math.max(1, Number(this.rifaEnum.cantidad || 1)) !== this.cantidadGuardadaRe) {
      this.error.set('Cambiaste "Boletas por celular" pero no lo guardaste. Pulsa "Guardar configuración" antes de enviar.');
      return;
    }
    const total = this.celularesAEnviarRe(lote);
    if (!confirm(`Se enviará el aviso a ${total} celulares. Cada uno recibirá ${this.cantidadGuardadaRe} boletas cuando presione SOLICITAR BOLETAS. ¿Continuar?`)) return;
    this.enviandoRe.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.enviarLoteRifaEnumerada(lote.id, this.incluirRepetidosRe).subscribe({
      next: (l) => {
        this.setLoteRe(l);
        this.enviandoRe.set(false);
      },
      error: (err) => {
        this.enviandoRe.set(false);
        this.error.set(err?.error?.detail || 'No fue posible iniciar el envío.');
      },
    });
  }

  retirable(b: RifaEnumeradaBoleta): boolean {
    return b.estado_envio === 'enviada' && !b.pagada && !b.retirada;
  }

  estadoBoletaRe(b: RifaEnumeradaBoleta): string {
    if (b.retirada) return 'Retirada';
    if (b.pagada) return 'Pagada';
    if (b.estado_envio === 'error') return 'No enviada';
    if (b.estado_envio === 'pendiente') return 'Enviando...';
    return 'Sin pagar';
  }

  toggleRetiro(id: number) {
    const actual = this.seleccionRetiro();
    this.seleccionRetiro.set(actual.includes(id) ? actual.filter((x) => x !== id) : [...actual, id]);
  }

  buscarRetiro() {
    this.cargarBoletasRetiro('nuevo');
  }

  // 'nuevo': consulta pedida por el usuario; 'tras-accion': conserva el mensaje de éxito; 'refresco': no toca la selección.
  private cargarBoletasRetiro(modo: 'nuevo' | 'tras-accion' | 'refresco') {
    if (modo !== 'refresco') {
      this.buscandoRetiro.set(true);
      this.error.set('');
      this.seleccionRetiro.set([]);
    }
    if (modo === 'nuevo') {
      this.ok.set('');
      this.boletasRetiro.set(null);
    }
    this.svc.getBoletasCelularRifaEnumerada(this.celularRetiro.trim()).subscribe({
      next: (res) => {
        this.boletasRetiro.set(res.boletas);
        this.buscandoRetiro.set(false);
        this.programarRefrescoRetiro(res.boletas);
      },
      error: (err) => {
        this.buscandoRetiro.set(false);
        if (modo !== 'refresco') this.error.set(err?.error?.detail || 'No fue posible consultar las boletas.');
      },
    });
  }

  // Mientras haya boletas enviándose se vuelve a consultar sola.
  private programarRefrescoRetiro(boletas: RifaEnumeradaBoleta[]) {
    if (this.timerRetiro) clearTimeout(this.timerRetiro);
    this.timerRetiro = boletas.some((b) => b.estado_envio === 'pendiente')
      ? setTimeout(() => this.cargarBoletasRetiro('refresco'), 5000)
      : null;
  }

  private boletasParaReenviarRe(): RifaEnumeradaBoleta[] {
    return (this.boletasRetiro() || []).filter(
      (b) => !b.retirada && (b.estado_envio === 'enviada' || b.estado_envio === 'error') && (!this.soloNoPagadasRe || !b.pagada),
    );
  }

  conteoReenvioRe(): number {
    return this.boletasParaReenviarRe().length;
  }

  enviarManualRe() {
    const celular = this.celularRetiro.trim();
    const cantidad = Math.min(100, Math.max(1, Math.floor(Number(this.cantidadManual || 1))));
    if (!celular) return;
    if (!confirm(`Se asignarán ${cantidad} boletas nuevas al celular ${celular} y se enviarán por WhatsApp ahora (su ventana de 24 h debe estar abierta). ¿Continuar?`)) return;
    this.accionRe.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.enviarManualRifaEnumerada(celular, cantidad).subscribe({
      next: (res) => {
        this.accionRe.set(false);
        this.ok.set(`Boletas asignadas: ${res.numeros.join(', ')}. Se están enviando.`);
        this.cargarBoletasRetiro('tras-accion');
      },
      error: (err) => {
        this.accionRe.set(false);
        this.error.set(err?.error?.detail || 'No fue posible enviar las boletas.');
      },
    });
  }

  pagarSeleccionRe() {
    const boletas = this.boletasRetiro() || [];
    const ids = this.seleccionRetiro();
    if (!ids.length) return;
    const numeros = boletas.filter((b) => ids.includes(b.id)).map((b) => b.numero).join(', ');
    if (!confirm(`Se marcarán como pagadas las boletas ${numeros} del celular ${this.celularRetiro.trim()} y se le avisará por WhatsApp. ¿Continuar?`)) return;
    this.accionRe.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.pagarManualRifaEnumerada(this.celularRetiro.trim(), ids).subscribe({
      next: (res) => {
        this.accionRe.set(false);
        this.ok.set(`Pago registrado para las boletas ${res.numeros.join(', ')}.`);
        this.cargarBoletasRetiro('tras-accion');
      },
      error: (err) => {
        this.accionRe.set(false);
        this.error.set(err?.error?.detail || 'No fue posible registrar el pago.');
      },
    });
  }

  reenviarRe() {
    const total = this.conteoReenvioRe();
    if (!total) return;
    const cual = this.soloNoPagadasRe ? 'las boletas sin pagar' : 'todas las boletas';
    if (!confirm(`Se reenviarán ${cual} (${total}) al celular ${this.celularRetiro.trim()}. Cada una dirá si está pagada o pendiente de pago (su ventana de 24 h debe estar abierta). ¿Continuar?`)) return;
    this.accionRe.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.reenviarRifaEnumerada(this.celularRetiro.trim(), this.soloNoPagadasRe).subscribe({
      next: (res) => {
        this.accionRe.set(false);
        this.ok.set(`Reenviando ${res.numeros.length} boletas: ${res.numeros.join(', ')}.`);
        this.cargarBoletasRetiro('tras-accion');
      },
      error: (err) => {
        this.accionRe.set(false);
        this.error.set(err?.error?.detail || 'No fue posible reenviar las boletas.');
      },
    });
  }

  retirarSeleccion() {
    const boletas = this.boletasRetiro() || [];
    const ids = this.seleccionRetiro();
    if (!ids.length) return;
    const numeros = boletas.filter((b) => ids.includes(b.id)).map((b) => b.numero).join(', ');
    if (!confirm(`Se retirarán las boletas ${numeros} del celular ${this.celularRetiro.trim()}, se les avisará por WhatsApp y los números volverán al pool. ¿Continuar?`)) return;
    this.retirando.set(true);
    this.error.set('');
    this.ok.set('');
    this.svc.retirarBoletasRifaEnumerada(this.celularRetiro.trim(), ids).subscribe({
      next: (res) => {
        this.retirando.set(false);
        this.ok.set(`Boletas retiradas: ${res.numeros.join(', ')}.`);
        this.cargarBoletasRetiro('tras-accion');
      },
      error: (err) => {
        this.retirando.set(false);
        this.error.set(err?.error?.detail || 'No fue posible retirar las boletas.');
      },
    });
  }

  descargarRifaEnum() {
    this.exportandoRe.set(true);
    this.error.set('');
    this.svc.exportarRifaEnumerada(this.reDesde || undefined, this.reHasta || undefined).subscribe({
      next: (blob: Blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `rifa_enumerada_${this.reDesde || 'inicio'}_a_${this.reHasta || 'fin'}.xlsx`;
        a.click();
        URL.revokeObjectURL(url);
        this.exportandoRe.set(false);
      },
      error: () => {
        this.exportandoRe.set(false);
        this.error.set('No fue posible descargar el Excel.');
      },
    });
  }

  guardarTablaNum() {
    this.savingTablaNum.set(true);
    this.error.set('');
    this.ok.set('');

    const payload = {
      activo: !!this.tablaNum.activo,
      valor: Math.max(0, Number(this.tablaNum.valor || 0)),
    };

    this.svc.updateTablaNumerologica(payload).subscribe({
      next: (cfg) => {
        this.tablaNum = { ...cfg };
        this.savingTablaNum.set(false);
        this.ok.set('Configuración de Tabla numerológica guardada.');
      },
      error: (err) => {
        this.savingTablaNum.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  onFotoTablaNum(event: Event) {
    const input = event.target as HTMLInputElement;
    const archivo = input.files?.[0];
    if (!archivo) return;
    this.error.set('');
    this.ok.set('');

    if (archivo.type !== 'image/jpeg') {
      input.value = '';
      this.error.set('La foto debe ser JPG.');
      return;
    }

    this.subiendoFotoTablaNum.set(true);
    this.svc.subirFotoTablaNumerologica(archivo).subscribe({
      next: (cfg) => {
        this.tablaNum = { ...this.tablaNum, tiene_foto: cfg.tiene_foto };
        this.subiendoFotoTablaNum.set(false);
        input.value = '';
        this.ok.set('Foto de Tabla numerológica guardada.');
      },
      error: (err) => {
        this.subiendoFotoTablaNum.set(false);
        input.value = '';
        this.error.set(err?.error?.detail || 'No fue posible subir la foto.');
      },
    });
  }

  descargarTablaNum() {
    this.exportandoTablaNum.set(true);
    this.error.set('');
    this.svc.exportarTablaNumerologica(this.tablaNumDesde || undefined, this.tablaNumHasta || undefined).subscribe({
      next: (blob: Blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `tabla_numerologica_${this.tablaNumDesde || 'inicio'}_a_${this.tablaNumHasta || 'fin'}.xlsx`;
        a.click();
        URL.revokeObjectURL(url);
        this.exportandoTablaNum.set(false);
      },
      error: () => {
        this.exportandoTablaNum.set(false);
        this.error.set('No fue posible descargar las entregas.');
      },
    });
  }

  guardarRelampago() {
    this.savingRelampago.set(true);
    this.error.set('');
    this.ok.set('');

    const payload: NumeroRelampagoConfig = {
      activo: !!this.config.activo,
      valor: Math.max(0, Number(this.config.valor || 0)),
      numero: (this.config.numero || '').trim(),
    };

    this.svc.updateNumeroRelampago(payload).subscribe({
      next: (cfg) => {
        this.config = { ...cfg };
        this.savingRelampago.set(false);
        this.ok.set('Configuración de Número relámpago guardada.');
      },
      error: (err) => {
        this.savingRelampago.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  guardarRelampagoPers() {
    this.savingRelampagoPers.set(true);
    this.error.set('');
    this.ok.set('');

    const payload: RelampagoPersonalizadoConfig = {
      activo: !!this.relampagoPers.activo,
      valor: Math.max(0, Number(this.relampagoPers.valor || 0)),
      vigencia_dias: Math.max(1, Number(this.relampagoPers.vigencia_dias || 1)),
      rifa_activo: !!this.relampagoPers.rifa_activo,
      rifa_descripcion: (this.relampagoPers.rifa_descripcion || '').trim(),
    };

    this.svc.updateRelampagoPersonalizado(payload).subscribe({
      next: (cfg) => {
        this.relampagoPers = { ...cfg };
        this.savingRelampagoPers.set(false);
        this.ok.set('Configuración de Número relámpago personalizado guardada.');
      },
      error: (err) => {
        this.savingRelampagoPers.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  descargarNumerosRifa() {
    this.exportandoRifa.set(true);
    this.error.set('');
    this.svc.exportarNumerosRifa(this.rifaDesde || undefined, this.rifaHasta || undefined).subscribe({
      next: (blob: Blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `numeros_rifa_${this.rifaDesde || 'inicio'}_a_${this.rifaHasta || 'fin'}.xlsx`;
        a.click();
        URL.revokeObjectURL(url);
        this.exportandoRifa.set(false);
      },
      error: () => {
        this.exportandoRifa.set(false);
        this.error.set('No fue posible descargar los números entregados.');
      },
    });
  }

  guardarConferencia() {
    this.savingConferencia.set(true);
    this.error.set('');
    this.ok.set('');

    const payload: ConferenciaConfig = {
      activo: !!this.conferencia.activo,
      valor: Math.max(0, Number(this.conferencia.valor || 0)),
      fecha_aviso: (this.conferencia.fecha_aviso || '').trim(),
      link_youtube: (this.conferencia.link_youtube || '').trim(),
    };

    this.svc.updateConferencia(payload).subscribe({
      next: (cfg) => {
        this.conferencia = { ...cfg };
        this.savingConferencia.set(false);
        this.ok.set('Configuración de Conferencia guardada.');
      },
      error: (err) => {
        this.savingConferencia.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  guardarConferenciaVip() {
    this.savingConferenciaVip.set(true);
    this.error.set('');
    this.ok.set('');

    const payload: ConferenciaVipConfig = {
      activo: !!this.conferenciaVip.activo,
      valor: Math.max(0, Number(this.conferenciaVip.valor || 0)),
      fecha_aviso: (this.conferenciaVip.fecha_aviso || '').trim(),
      link_youtube: (this.conferenciaVip.link_youtube || '').trim(),
    };

    this.svc.updateConferenciaVip(payload).subscribe({
      next: (cfg) => {
        this.conferenciaVip = { ...cfg };
        this.savingConferenciaVip.set(false);
        this.ok.set('Configuración de Conferencia VIP guardada.');
      },
      error: (err) => {
        this.savingConferenciaVip.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }

  guardarVip() {
    this.savingVip.set(true);
    this.error.set('');
    this.ok.set('');

    const payload: VipConfig = {
      activo: !!this.vip.activo,
      valor: Math.max(0, Number(this.vip.valor || 0)),
    };

    this.svc.updateVip(payload).subscribe({
      next: (cfg) => {
        this.vip = { ...cfg };
        this.savingVip.set(false);
        this.ok.set('Configuración de VIP guardada.');
      },
      error: (err) => {
        this.savingVip.set(false);
        this.error.set(err?.error?.detail || 'No fue posible guardar la configuración.');
      },
    });
  }
}
