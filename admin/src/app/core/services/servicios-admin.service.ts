import { Injectable } from '@angular/core';
import { HttpClient, HttpParams } from '@angular/common/http';
import { environment } from '../../../environments/environment';

export interface NumeroRelampagoConfig {
  activo: boolean;
  valor: number;
  numero: string;
}

export interface VipConfig {
  activo: boolean;
  valor: number;
}

export interface TablaNumerologicaConfig {
  activo: boolean;
  valor: number;
  tiene_foto: boolean;
}

export interface RifaEnumeradaConfig {
  activo: boolean;
  valor: number;
  cantidad: number;
  tiene_base: boolean;
  entrega_abierta: boolean;
}

export interface RifaEnumeradaBoleta {
  id: number;
  numero: string;
  estado_envio: string;
  pagada: boolean;
  retirada: boolean;
  fecha: string | null;
  error: string | null;
}

export interface RifaEnumeradaBoletasCelular {
  celular: string;
  boletas: RifaEnumeradaBoleta[];
}

export interface VipMasivoConfig {
  dias: number;
}

export interface VipMasivoLote {
  id: number;
  archivo: string;
  estado: 'cargado' | 'procesando' | 'finalizado';
  dias: number;
  enviar_bienvenida: boolean;
  total_filas: number;
  validas: number;
  invalidas: number;
  duplicadas: number;
  creados: number;
  activados: number;
  omitidos_vip_activo: number;
  errores: number;
  invitados: number;
  invalidas_detalle: { fila: number; valor: string }[];
}

export interface RifaEnumeradaLote {
  id: number;
  estado: 'cargado' | 'enviando' | 'finalizado';
  archivo: string;
  total_filas: number;
  validas: number;
  invalidas: number;
  duplicadas: number;
  ya_recibieron: number;
  invalidas_detalle: { fila: number; valor: string }[];
  avisos_total: number;
  avisos_enviados: number;
  avisos_pendientes: number;
  errores_total: number;
  solicitaron: number;
  boletas_enviadas: number;
  errores: { celular: string; error: string | null }[];
}

export interface RelampagoPersonalizadoConfig {
  activo: boolean;
  valor: number;
  vigencia_dias: number;
  rifa_activo: boolean;
  rifa_descripcion: string;
}

export interface ConferenciaConfig {
  activo: boolean;
  valor: number;
  fecha_aviso: string;
  link_youtube: string;
}

export interface ConferenciaVipConfig {
  activo: boolean;
  valor: number;
  fecha_aviso: string;
  link_youtube: string;
}

@Injectable({ providedIn: 'root' })
export class ServiciosAdminService {
  private base = `${environment.apiUrl}/admin/servicios`;

  constructor(private http: HttpClient) {}

  getNumeroRelampago() {
    return this.http.get<NumeroRelampagoConfig>(`${this.base}/numero-relampago`);
  }

  updateNumeroRelampago(payload: NumeroRelampagoConfig) {
    return this.http.put<NumeroRelampagoConfig>(`${this.base}/numero-relampago`, payload);
  }

  getVip() {
    return this.http.get<VipConfig>(`${this.base}/vip`);
  }

  updateVip(payload: VipConfig) {
    return this.http.put<VipConfig>(`${this.base}/vip`, payload);
  }

  getTablaNumerologica() {
    return this.http.get<TablaNumerologicaConfig>(`${this.base}/tabla-numerologica`);
  }

  updateTablaNumerologica(payload: { activo: boolean; valor: number }) {
    return this.http.put<TablaNumerologicaConfig>(`${this.base}/tabla-numerologica`, payload);
  }

  subirFotoTablaNumerologica(foto: File) {
    const form = new FormData();
    form.append('foto', foto);
    return this.http.post<TablaNumerologicaConfig>(`${this.base}/tabla-numerologica/foto`, form);
  }

  exportarTablaNumerologica(fechaInicio?: string, fechaFin?: string) {
    let params = new HttpParams();
    if (fechaInicio) params = params.set('fecha_inicio', fechaInicio);
    if (fechaFin) params = params.set('fecha_fin', fechaFin);
    return this.http.get(`${this.base}/tabla-numerologica/exportar`, { params, responseType: 'blob' });
  }

  getRifaEnumerada() {
    return this.http.get<RifaEnumeradaConfig>(`${this.base}/rifa-enumerada`);
  }

  updateRifaEnumerada(payload: { activo: boolean; valor: number; cantidad: number }) {
    return this.http.put<RifaEnumeradaConfig>(`${this.base}/rifa-enumerada`, payload);
  }

  updateEntregaRifaEnumerada(abierta: boolean) {
    return this.http.put<RifaEnumeradaConfig>(`${this.base}/rifa-enumerada/entrega`, { abierta });
  }

  subirBaseRifaEnumerada(imagen: File) {
    const form = new FormData();
    form.append('imagen', imagen);
    return this.http.post<RifaEnumeradaConfig>(`${this.base}/rifa-enumerada/base`, form);
  }

  cargarExcelRifaEnumerada(archivo: File) {
    const form = new FormData();
    form.append('archivo', archivo);
    return this.http.post<RifaEnumeradaLote>(`${this.base}/rifa-enumerada/lote`, form);
  }

  getUltimoLoteRifaEnumerada() {
    return this.http.get<RifaEnumeradaLote | null>(`${this.base}/rifa-enumerada/lote/ultimo`);
  }

  getLoteRifaEnumerada(id: number) {
    return this.http.get<RifaEnumeradaLote>(`${this.base}/rifa-enumerada/lote/${id}`);
  }

  enviarLoteRifaEnumerada(id: number, incluirRepetidos: boolean) {
    return this.http.post<RifaEnumeradaLote>(`${this.base}/rifa-enumerada/lote/${id}/enviar`, { incluir_repetidos: incluirRepetidos });
  }

  getBoletasCelularRifaEnumerada(celular: string) {
    return this.http.get<RifaEnumeradaBoletasCelular>(`${this.base}/rifa-enumerada/celular/${encodeURIComponent(celular)}`);
  }

  retirarBoletasRifaEnumerada(celular: string, boletaIds: number[]) {
    return this.http.post<{ numeros: string[] }>(`${this.base}/rifa-enumerada/retirar`, { celular, boleta_ids: boletaIds });
  }

  enviarManualRifaEnumerada(celular: string, cantidad: number) {
    return this.http.post<{ numeros: string[] }>(`${this.base}/rifa-enumerada/manual/enviar`, { celular, cantidad });
  }

  pagarManualRifaEnumerada(celular: string, boletaIds: number[]) {
    return this.http.post<{ numeros: string[] }>(`${this.base}/rifa-enumerada/manual/pagar`, { celular, boleta_ids: boletaIds });
  }

  reenviarRifaEnumerada(celular: string, soloNoPagadas: boolean) {
    return this.http.post<{ numeros: string[] }>(`${this.base}/rifa-enumerada/manual/reenviar`, { celular, solo_no_pagadas: soloNoPagadas });
  }

  exportarRifaEnumerada(fechaInicio?: string, fechaFin?: string) {
    let params = new HttpParams();
    if (fechaInicio) params = params.set('fecha_inicio', fechaInicio);
    if (fechaFin) params = params.set('fecha_fin', fechaFin);
    return this.http.get(`${this.base}/rifa-enumerada/exportar`, { params, responseType: 'blob' });
  }

  getVipMasivoConfig() {
    return this.http.get<VipMasivoConfig>(`${this.base}/vip-masivo/config`);
  }

  updateVipMasivoConfig(dias: number) {
    return this.http.put<VipMasivoConfig>(`${this.base}/vip-masivo/config`, { dias });
  }

  cargarExcelVipMasivo(archivo: File, dias: number, bienvenida: boolean) {
    const form = new FormData();
    form.append('archivo', archivo);
    return this.http.post<VipMasivoLote>(`${this.base}/vip-masivo/lote?dias=${dias}&bienvenida=${bienvenida}`, form);
  }

  getUltimoLoteVipMasivo() {
    return this.http.get<VipMasivoLote | null>(`${this.base}/vip-masivo/lote/ultimo`);
  }

  getLoteVipMasivo(id: number) {
    return this.http.get<VipMasivoLote>(`${this.base}/vip-masivo/lote/${id}`);
  }

  procesarLoteVipMasivo(id: number) {
    return this.http.post<VipMasivoLote>(`${this.base}/vip-masivo/lote/${id}/procesar`, {});
  }

  exportarVipMasivo() {
    return this.http.get(`${this.base}/vip-masivo/exportar`, { responseType: 'blob' });
  }

  previewGanadoresVipMasivo() {
    return this.http.get<{ total: number }>(`${this.base}/vip-masivo/ganadores/preview`);
  }

  terminarVipGanadoresMasivo() {
    return this.http.post<{ total: number }>(`${this.base}/vip-masivo/ganadores/terminar-vip`, {});
  }

  getRelampagoPersonalizado() {
    return this.http.get<RelampagoPersonalizadoConfig>(`${this.base}/relampago-personalizado`);
  }

  updateRelampagoPersonalizado(payload: RelampagoPersonalizadoConfig) {
    return this.http.put<RelampagoPersonalizadoConfig>(`${this.base}/relampago-personalizado`, payload);
  }

  exportarNumerosRifa(fechaInicio?: string, fechaFin?: string) {
    let params = new HttpParams();
    if (fechaInicio) params = params.set('fecha_inicio', fechaInicio);
    if (fechaFin) params = params.set('fecha_fin', fechaFin);
    return this.http.get(`${this.base}/relampago-personalizado/rifa/exportar`, { params, responseType: 'blob' });
  }

  getConferencia() {
    return this.http.get<ConferenciaConfig>(`${this.base}/conferencia`);
  }

  updateConferencia(payload: ConferenciaConfig) {
    return this.http.put<ConferenciaConfig>(`${this.base}/conferencia`, payload);
  }

  getConferenciaVip() {
    return this.http.get<ConferenciaVipConfig>(`${this.base}/conferencia-vip`);
  }

  updateConferenciaVip(payload: ConferenciaVipConfig) {
    return this.http.put<ConferenciaVipConfig>(`${this.base}/conferencia-vip`, payload);
  }
}
